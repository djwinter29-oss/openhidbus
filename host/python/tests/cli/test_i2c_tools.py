# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

import errno
import io
from dataclasses import replace

import pytest

from openhidbus import CompletionUnknownError, DeviceError, TransportError
from openhidbus.cli import app as cli
from openhidbus.i2c import SMBus
from openhidbus.ohbp.i2c_commands import I2cTransferResult
from openhidbus.ohbp.i2c_info import I2cInfo
from openhidbus.ohbp.reports import DeviceIdentity
from tests.backend.channel_fakes import ReportAdapter, _identity
from tests.backend.fakes import install_fake_hid
from tests.cli.fakes import FakeAdapter
from tests.fixtures import i2c_info_report, identity_report
from tests.i2c.fakes import FakeI2cChannel


def command(tool, *args):
    return [
        tool,
        "--device",
        "adapter",
        "--i2c-rate-hz",
        "100000",
        "-y",
        "0",
        *args,
    ]


def test_i2cdetect_reports_spi_descriptor_mismatch_without_bus_output(monkeypatch, capsys):
    module = install_fake_hid(monkeypatch)
    descriptor = bytes(module.handle.get_report_descriptor())
    monkeypatch.setattr(
        module.handle,
        "get_report_descriptor",
        lambda: descriptor.replace(bytes.fromhex("85 40 09 06"), bytes.fromhex("85 40 09 05")),
    )
    assert cli.main(["i2cdetect", "-y", "0"]) == 1
    assert "Feature report 0x40 has usage 0x05; expected 0x06" in capsys.readouterr().err
    assert module.handle.output == []


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("i2cget", ["-y", "0", "0x50"]),
        ("i2cset", ["-y", "0", "0x50", "0x10"]),
        ("i2ctransfer", ["-y", "0", "r1@0x50"]),
        ("i2cdetect", ["-y", "0"]),
    ],
)
def test_i2c_uses_reported_clock_without_rate_or_history(monkeypatch, capsys, tool, arguments):
    channel = FakeI2cChannel()
    adapter = FakeAdapter(i2c=channel)
    opened = []
    monkeypatch.setattr(
        cli, "open_adapter", lambda selector, **kwargs: opened.append(kwargs) or adapter
    )
    assert cli.main([tool, *arguments]) == 0
    assert opened == [{"bus_io": True}]
    assert set(channel.rates) == {None}
    if tool == "i2cdetect":
        assert channel.calls == [("write_probe", address) for address in range(0x08, 0x78)]
    else:
        assert len(channel.calls) == 1
    assert capsys.readouterr().err == ""


def test_i2c_unavailable_reported_clock_prevents_bus_work(monkeypatch, capsys):
    channel = FakeI2cChannel()
    adapter = FakeAdapter(i2c=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda *args, **kwargs: adapter)

    def invalid_info(*args):
        raise ValueError("invalid I2C INFO")

    monkeypatch.setattr(adapter, "get_i2c_info", invalid_info)
    assert cli.main(["i2cdetect", "-y", "0"]) == 1
    assert "invalid I2C INFO" in capsys.readouterr().err
    assert not channel.calls
    assert adapter.closed == 1


class _ClosedAfterHeader(io.StringIO):
    """Standard output whose reader leaves after the scan header."""

    def write(self, text):
        if "\n" in self.getvalue():
            raise BrokenPipeError(32, "Broken pipe")
        return super().write(text)


def test_i2cdetect_stops_quietly_when_output_reader_leaves(monkeypatch, capsys):
    adapter = FakeAdapter(i2c=FakeI2cChannel())
    probes = []

    def write_quick(bus, address, force=None):
        probes.append(address)
        raise DeviceError(0x10, 0)

    monkeypatch.setattr(SMBus, "write_quick", write_quick)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    output = _ClosedAfterHeader()
    monkeypatch.setattr("sys.stdout", output)

    assert cli.main(command("i2cdetect")) == 1
    assert output.getvalue().count("\n") == 1
    # No probe follows the failed write.
    assert probes == []
    assert capsys.readouterr().err == ""
    assert adapter.closed == 1


def test_i2cdetect_reports_output_write_failure_once(monkeypatch, capsys):
    adapter = FakeAdapter(i2c=FakeI2cChannel())
    probes = []

    def write_quick(bus, address, force=None):
        probes.append(address)
        raise DeviceError(0x10, 0)

    class Full(io.StringIO):
        def write(self, text):
            raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(SMBus, "write_quick", write_quick)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    monkeypatch.setattr("sys.stdout", Full())

    assert cli.main(command("i2cdetect")) == 1
    assert capsys.readouterr().err == (
        "ohbp: cannot write output: [Errno 28] No space left on device\n"
    )
    assert probes == []
    assert adapter.closed == 1


@pytest.mark.parametrize("state", [0, 3])
def test_i2cdetect_does_not_implicitly_set_clock(monkeypatch, capsys, state):
    class Adapter(ReportAdapter):
        selector = "adapter"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    info = replace(info, state=state)
    adapter = Adapter(i2c_info=info)
    monkeypatch.setattr(cli, "open_adapter", lambda *args, **kwargs: adapter)

    status = cli.main(
        [
            "i2cdetect",
            "-y",
            "0",
            "--start-address",
            "0x08",
            "--end-address",
            "0x08",
        ]
    )
    assert status == (0 if state == 0 else 1)
    assert adapter.commands == ([] if state == 3 else [0x20])
    assert adapter.i2c_infos[0].clock_hz == info.clock_hz
    error = capsys.readouterr().err
    assert ("I2C channel is not Ready" in error) if state == 3 else error == ""


def test_i2cdetect_scans_with_write_probes_and_formats_found_addresses(monkeypatch, capsys):
    channel = FakeI2cChannel()
    adapter = FakeAdapter(i2c=channel)
    probes = []

    def write_quick(bus, address, force=None):
        probes.append(address)
        if address not in (0x08, 0x0A):
            raise DeviceError(0x10, 0)

    monkeypatch.setattr(SMBus, "write_quick", write_quick)
    opened = []
    monkeypatch.setattr(
        cli,
        "open_adapter",
        lambda selector, **kwargs: opened.append((selector, kwargs)) or adapter,
    )
    args = command("i2cdetect", "--start-address", "0x08", "--end-address", "0x0b")

    assert cli.main(args) == 0
    output = capsys.readouterr().out
    assert probes == [0x08, 0x09, 0x0A, 0x0B]
    assert opened == [("adapter", {"bus_io": True})]
    assert output.splitlines()[1].rstrip().endswith("08 -- 0a --")
    assert channel.calls == []
    assert channel.closed == 1
    assert adapter.closed == 1


def test_i2cdetect_uses_explicit_channel_write_probes(monkeypatch, capsys):
    channel = FakeI2cChannel()
    adapter = FakeAdapter(i2c=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    assert cli.main(command("i2cdetect", "--start-address", "0x08", "--end-address", "0x09")) == 0
    assert channel.calls == [("write_probe", 0x08), ("write_probe", 0x09)]
    assert capsys.readouterr().out.splitlines()[1].rstrip().endswith("08 09")


def test_i2cdetect_read_mode_uses_read_probes(monkeypatch, capsys):
    channel = FakeI2cChannel(read_direction_probe=True)
    adapter = FakeAdapter(i2c=channel)
    probes = []

    def read_quick(bus, address, force=None):
        probes.append(address)
        if address != 0x09:
            raise DeviceError(0x10, 0)

    monkeypatch.setattr(SMBus, "read_quick", read_quick)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    assert (
        cli.main(
            command(
                "i2cdetect",
                "--probe-mode",
                "read",
                "--start-address",
                "0x08",
                "--end-address",
                "0x0a",
            )
        )
        == 0
    )
    output = capsys.readouterr().out
    assert probes == [0x08, 0x09, 0x0A]
    assert output.splitlines()[1].rstrip().endswith("-- 09 --")


def test_i2cdetect_column_headings_align_with_addresses(monkeypatch, capsys):
    adapter = FakeAdapter(i2c=FakeI2cChannel())
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    monkeypatch.setattr(SMBus, "write_quick", lambda bus, address, force=None: None)
    assert cli.main(command("i2cdetect", "--start-address", "0x10", "--end-address", "0x1f")) == 0
    header, _, row = capsys.readouterr().out.splitlines()[:3]
    for address in range(0x10, 0x20):
        assert header.index(f"{address & 0x0F:x}") == row.index(f" {address:02x}") + 2


def test_i2cdetect_flushes_each_result_before_the_next_probe(monkeypatch):
    class FlushedOutput(io.StringIO):
        def __init__(self):
            super().__init__()
            self.flushed = ""

        def flush(self):
            self.flushed = self.getvalue()
            super().flush()

    output = FlushedOutput()
    snapshots = []
    adapter = FakeAdapter(i2c=FakeI2cChannel())

    def write_quick(bus, address, force=None):
        snapshots.append(output.flushed)
        if address == 0x09:
            raise DeviceError(0x10, 0)
        if address == 0x0A:
            raise CompletionUnknownError("response timed out")

    monkeypatch.setattr(cli.sys, "stdout", output)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    monkeypatch.setattr(SMBus, "write_quick", write_quick)
    assert cli.main(command("i2cdetect", "--start-address", "0x08", "--end-address", "0x0b")) == 1
    assert snapshots[0].startswith("     0  1  2")
    assert snapshots[0].rstrip().endswith("00:")
    assert snapshots[1].rstrip().endswith("08")
    assert snapshots[2].rstrip().endswith("08 --")
    assert output.getvalue().splitlines()[1].rstrip().endswith("08 -- ?? ??")


def test_i2cdetect_streams_across_row_boundary(monkeypatch):
    output = io.StringIO()
    snapshots = []
    adapter = FakeAdapter(i2c=FakeI2cChannel())

    def write_quick(bus, address, force=None):
        snapshots.append(output.getvalue())

    monkeypatch.setattr(cli.sys, "stdout", output)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    monkeypatch.setattr(SMBus, "write_quick", write_quick)
    assert cli.main(command("i2cdetect", "--start-address", "0x0f", "--end-address", "0x10")) == 0
    assert snapshots[0].rstrip().endswith("00:")
    assert snapshots[1].endswith("0f\n10:")
    assert output.getvalue().splitlines()[2].rstrip().endswith("10")


def test_i2cdetect_requires_advertised_read_probe_without_bus_activity(monkeypatch, capsys):
    channel = FakeI2cChannel(read_direction_probe=False)
    adapter = FakeAdapter(i2c=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    assert (
        cli.main(
            command(
                "i2cdetect",
                "--probe-mode",
                "read",
                "--start-address",
                "0x08",
                "--end-address",
                "0x08",
            )
        )
        == 1
    )
    error = capsys.readouterr().err
    assert "does not advertise read-direction address probes" in error
    assert "ohbp device info" in error
    assert channel.calls == []
    assert channel.closed == 1


def test_i2cdetect_prompts_before_read_probe_and_warns_about_stuck_bus(monkeypatch, capsys):
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO("\n"))
    monkeypatch.setattr(cli, "open_adapter", lambda *args, **kwargs: pytest.fail("opened HID"))
    assert (
        cli.main(
            [
                "i2cdetect",
                "--i2c-rate-hz",
                "100000",
                "--probe-mode",
                "read",
                "--start-address",
                "0x08",
                "--end-address",
                "0x08",
                "0",
            ]
        )
        == 1
    )
    error = capsys.readouterr().err
    assert "holding SDA low" in error
    assert "Aborted" in error


def test_i2cdetect_requires_advertised_write_probe(monkeypatch, capsys):
    channel = FakeI2cChannel(probe=False)
    adapter = FakeAdapter(i2c=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    assert cli.main(command("i2cdetect", "--start-address", "0x08", "--end-address", "0x08")) == 1
    error = capsys.readouterr().err
    assert "does not advertise write-direction address probes" in error
    assert "ohbp device info" in error
    assert channel.calls == []


def test_i2cdetect_stops_on_non_nack_and_reports_partial_results(monkeypatch, capsys):
    channel = FakeI2cChannel()
    adapter = FakeAdapter(i2c=channel)
    probes = []

    def write_quick(bus, address, force=None):
        probes.append(address)
        if address == 0x0A:
            raise DeviceError(0x12, 0)
        if address == 0x09:
            raise DeviceError(0x10, 0)

    monkeypatch.setattr(SMBus, "write_quick", write_quick)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    assert cli.main(command("i2cdetect", "--start-address", "0x08", "--end-address", "0x0b")) == 1
    captured = capsys.readouterr()
    assert probes == [0x08, 0x09, 0x0A]
    assert "scan incomplete" in captured.err
    assert captured.out.splitlines()[1].rstrip().endswith("08 -- ?? ??")
    assert "device error" in captured.err


def test_i2cdetect_interruption_preserves_accepted_results_without_retry(monkeypatch, capsys):
    channel = FakeI2cChannel()
    adapter = FakeAdapter(i2c=channel)
    calls = []

    def interrupt_second(bus, address, force=None):
        calls.append(address)
        if address == 0x09:
            error = KeyboardInterrupt()
            error.write_error = TimeoutError("write timeout")
            error.completion_error = CompletionUnknownError("response timeout")
            raise error

    monkeypatch.setattr(SMBus, "write_quick", interrupt_second)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    assert cli.main(command("i2cdetect", "--start-address", "0x08", "--end-address", "0x0a")) == 130
    captured = capsys.readouterr()
    assert "08 ?? ??" in captured.out
    assert "scan incomplete" in captured.err
    assert "may have executed" in captured.err
    assert "Output submission failed (TimeoutError)" in captured.err
    assert "response reconciliation failed (CompletionUnknownError)" in captured.err
    assert calls == [0x08, 0x09]


@pytest.mark.parametrize(("status", "expected"), [(0, "08 09 ??"), (0x10, "08 -- ??")])
def test_i2cdetect_keeps_committed_interrupted_probe(monkeypatch, capsys, status, expected):
    adapter = FakeAdapter(i2c=FakeI2cChannel())
    calls = []

    def interrupt_second(bus, address, force=None):
        calls.append(address)
        if address == 0x09:
            error = KeyboardInterrupt()
            error.request_result = I2cTransferResult(status, 0, b"")
            raise error

    monkeypatch.setattr(SMBus, "write_quick", interrupt_second)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    assert cli.main(command("i2cdetect", "--start-address", "0x08", "--end-address", "0x0a")) == 130
    captured = capsys.readouterr()
    assert expected in captured.out
    assert "scan incomplete" in captured.err
    assert calls == [0x08, 0x09]


def test_interrupted_i2cget_reports_known_partial_result(monkeypatch, capsys):
    adapter = FakeAdapter(i2c=FakeI2cChannel())

    def interrupt(*args, **kwargs):
        error = KeyboardInterrupt()
        error.request_result = I2cTransferResult(0x14, 1, b"\xab")
        raise error

    monkeypatch.setattr(SMBus, "read_word_data", interrupt)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    assert cli.main(command("i2cget", "0x50", "0x10", "w")) == 130
    captured = capsys.readouterr()
    assert "0xab" in captured.out
    assert "partial read data from interrupted operation" in captured.err
    assert "status 0x14" in captured.err


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        ((0x09, None), "RESOURCE_BUSY"),
        ((0, 100_000), "100000"),
        (0x09, "RESOURCE_BUSY"),
    ],
)
def test_interrupted_control_reports_retained_result(monkeypatch, capsys, result, expected):
    adapter = FakeAdapter(i2c=FakeI2cChannel())

    def interrupt(*args, **kwargs):
        error = KeyboardInterrupt()
        error.request_result = result
        error.bus_operation_not_submitted = True
        raise error

    monkeypatch.setattr(SMBus, "read_byte", interrupt)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    assert cli.main(command("i2cget", "0x50")) == 130
    error = capsys.readouterr().err
    assert expected in error
    assert "bus operation was not submitted" in error
    if result in ((0x09, None), 0x09):
        assert "shared hardware" in error
    else:
        assert "INFO" in error


def test_interrupted_internal_result_gives_recovery_guidance(monkeypatch, capsys):
    adapter = FakeAdapter(i2c=FakeI2cChannel())

    def interrupt(*args, **kwargs):
        error = KeyboardInterrupt()
        error.request_result = I2cTransferResult(0x15, 0, b"")
        raise error

    monkeypatch.setattr(SMBus, "read_byte", interrupt)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    assert cli.main(command("i2cget", "0x50")) == 130
    error = capsys.readouterr().err
    assert "status 0x15" in error
    assert "stop using the channel" in error
    assert "ohbp device reset" in error


@pytest.mark.parametrize("interrupted", [False, True])
def test_cli_reports_confirmed_control_when_info_check_fails(monkeypatch, capsys, interrupted):
    adapter = FakeAdapter(i2c=FakeI2cChannel())

    def fail(*args, **kwargs):
        error = KeyboardInterrupt() if interrupted else CompletionUnknownError("INFO failed")
        error.control_result = (0, 100_000)
        error.bus_operation_not_submitted = True
        raise error

    monkeypatch.setattr(SMBus, "read_byte", fail)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    assert cli.main(command("i2cget", "0x50")) == (130 if interrupted else 1)
    error = capsys.readouterr().err
    assert "control response: status 0x00 (OK), accepted clock 100000 Hz" in error
    assert "INFO confirmation incomplete" in error
    assert "bus operation was not submitted" in error
    assert "submitted work may have executed" not in error


@pytest.mark.parametrize(
    ("option", "value"),
    [
        ("--start-address", "0x07"),
        ("--end-address", "0x78"),
    ],
)
def test_i2cdetect_rejects_reserved_addresses_before_open(monkeypatch, option, value):
    monkeypatch.setattr(cli, "open_adapter", lambda *args, **kwargs: pytest.fail("opened HID"))
    assert cli.main(command("i2cdetect", option, value)) == 1


def test_i2cdetect_rejects_reversed_range_before_open(monkeypatch):
    monkeypatch.setattr(cli, "open_adapter", lambda *args, **kwargs: pytest.fail("opened HID"))
    assert cli.main(command("i2cdetect", "--start-address", "0x20", "--end-address", "0x10")) == 1


@pytest.mark.parametrize(
    ("tool", "arguments", "call", "output"),
    [
        ("i2cget", ["0x50"], (0x50, b"", 1), "0x00\n"),
        ("i2cget", ["0x50", "0x10"], (0x50, b"\x10", 1), "0x00\n"),
        ("i2cget", ["0x50", "0x10", "w"], (0x50, b"\x10", 2), "0x0100\n"),
        ("i2cget", ["0x50", "0x10", "i", "3"], (0x50, b"\x10", 3), "0x00 0x01 0x02\n"),
        ("i2cset", ["0x50", "0x10"], (0x50, b"\x10", 0), ""),
        ("i2cset", ["0x50", "0x10", "0xab"], (0x50, b"\x10\xab", 0), ""),
        ("i2cset", ["0x50", "0x10", "0xabcd", "w"], (0x50, b"\x10\xcd\xab", 0), ""),
        ("i2cset", ["0x50", "0x10", "1", "2", "i"], (0x50, b"\x10\x01\x02", 0), ""),
        ("i2ctransfer", ["r2@0x50"], (0x50, b"", 2), "0x00 0x01\n"),
        ("i2ctransfer", ["w2@0x50", "0x10", "0xab"], (0x50, b"\x10\xab", 0), ""),
        ("i2ctransfer", ["w1@0x50", "0x10", "r2"], (0x50, b"\x10", 2), "0x00 0x01\n"),
        ("i2ctransfer", ["w2@0x50", "0x10", "0xab", "r2"], (0x50, b"\x10\xab", 2), "0x00 0x01\n"),
        ("i2ctransfer", ["w1@0x50", "0x10", "r2@0x50"], (0x50, b"\x10", 2), "0x00 0x01\n"),
    ],
)
def test_i2c_tools_syntax_executes_one_transaction(
    monkeypatch, capsys, tool, arguments, call, output
):
    channel = FakeI2cChannel()
    adapter = FakeAdapter(i2c=channel)
    seen = []
    monkeypatch.setattr(
        cli,
        "open_adapter",
        lambda selector, **kwargs: seen.append((selector, kwargs)) or adapter,
    )
    assert cli.main(command(tool, *arguments)) == 0
    captured = capsys.readouterr()
    assert captured.out == output
    assert captured.err == ""
    assert seen == [("adapter", {"bus_io": True})]
    assert channel.calls == [call]
    assert channel.closed == 1
    assert adapter.closed == 1


def test_device_selector_is_optional_for_single_discovered_adapter(monkeypatch, capsys):
    channel = FakeI2cChannel()
    adapter = FakeAdapter(i2c=channel)
    seen = []
    monkeypatch.setattr(
        cli, "open_adapter", lambda selector, **kwargs: seen.append(selector) or adapter
    )
    args = [
        "i2cget",
        "--i2c-rate-hz",
        "100000",
        "-y",
        "0",
        "0x50",
    ]
    assert cli.main(args) == 0
    assert capsys.readouterr().out == "0x00\n"
    assert seen == [None]
    assert channel.calls == [(0x50, b"", 1)]


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("i2cget", ["0x50", "0x10", "c"]),
        ("i2cget", ["0x50", "0x10", "s"]),
        ("i2cget", ["0x50", "0x10", "bp"]),
        ("i2cget", ["0x50", "0x10", "i", "33"]),
        ("i2cset", ["0x50", "0x10", "0x100"]),
        ("i2cset", ["0x50", "0x10", "1", "2"]),
        ("i2cset", ["0x50", "0x10", "1", "s"]),
        ("i2ctransfer", ["r2"]),
        ("i2ctransfer", ["w2@0x50", "0x10"]),
        ("i2ctransfer", ["w2@0x50", "0x10", "0+"]),
        ("i2ctransfer", ["r0@0x50"]),
        ("i2ctransfer", ["r1@0x50", "w1", "0x10"]),
        ("i2ctransfer", ["w1@0x50", "0x10", "r1@0x51"]),
        ("i2ctransfer", ["w1@0x50", "0x10", "r1", "r1"]),
    ],
)
def test_invalid_or_unrepresentable_requests_never_open(monkeypatch, capsys, tool, arguments):
    monkeypatch.setattr(
        cli, "open_adapter", lambda selector, **kwargs: pytest.fail("invalid request opened HID")
    )
    assert cli.main(command(tool, *arguments)) == 1
    assert capsys.readouterr().err


@pytest.mark.parametrize(
    ("arguments", "detail"),
    [
        (["r33@0x50"], "I2C read is 33 bytes, above the channel's max_read of 32 bytes"),
        (["r70000@0x50"], "I2C read is 70000 bytes, above the channel's max_read of 32 bytes"),
        (
            ["w33@0x50", *["0x00"] * 33],
            "I2C write is 33 bytes, above the channel's max_write of 32",
        ),
    ],
)
def test_i2ctransfer_beyond_channel_limits_reports_detail_and_sends_nothing(
    monkeypatch, capsys, arguments, detail
):
    channel = FakeI2cChannel()
    adapter = FakeAdapter(i2c=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    assert cli.main(command("i2ctransfer", *arguments)) == 1
    assert detail in capsys.readouterr().err
    assert not channel.calls and channel.closed == 1


@pytest.mark.parametrize("answer", ["n\n", "\n", ""])
def test_confirmation_declined_before_open(monkeypatch, capsys, answer):
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO(answer))
    monkeypatch.setattr(
        cli, "open_adapter", lambda selector, **kwargs: pytest.fail("declined operation opened HID")
    )
    args = command("i2cget", "0x50", "0x10")
    args.remove("-y")
    assert cli.main(args) == 1
    assert "Aborted" in capsys.readouterr().err


def test_confirmation_accepted(monkeypatch, capsys):
    channel = FakeI2cChannel()
    adapter = FakeAdapter(i2c=channel)
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO("y\n"))
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    args = command("i2cget", "0x50", "0x10")
    args.remove("-y")
    assert cli.main(args) == 0
    warning = capsys.readouterr().err
    assert "WARNING" in warning
    assert "may alter the selected device" in warning
    assert channel.calls == [(0x50, b"\x10", 1)]


def test_unsupported_combined_transfer_fails_without_io(monkeypatch, capsys):
    channel = FakeI2cChannel(write_read=False)
    adapter = FakeAdapter(i2c=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    assert cli.main(command("i2ctransfer", "w1@0x50", "0x10", "r2")) == 1
    assert "not supported" in capsys.readouterr().err
    assert channel.calls == [] and channel.closed == 1


def test_i2ctransfer_uncertain_completion_does_not_retry(monkeypatch, capsys):
    channel = FakeI2cChannel()
    channel.response = CompletionUnknownError("timeout")
    adapter = FakeAdapter(i2c=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    assert cli.main(command("i2ctransfer", "w1@0x50", "0x10", "r2")) == 1
    assert "completion unknown" in capsys.readouterr().err
    assert channel.calls == [(0x50, b"\x10", 2)]
    assert channel.invalidated == 1 and channel.closed == 1


def test_i2c_failed_read_preserves_partial_data_and_unknown_write_count(monkeypatch, capsys):
    channel = FakeI2cChannel()
    channel.response = DeviceError(0x13, 0xFFFF, b"\x12")
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: FakeAdapter(i2c=channel))
    assert cli.main(command("i2cget", "0x50", "0x10", "w")) == 1
    result = capsys.readouterr()
    assert result.out == "0x12\n"
    assert "partial read data from failed operation" in result.err
    assert "write count unknown" in result.err
    assert "read count 1" in result.err


def test_i2c_reports_confirmed_clock_before_later_failure(monkeypatch, capsys):
    channel = FakeI2cChannel()
    error = DeviceError(0x09, 0)
    channel.response = error
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: FakeAdapter(i2c=channel))

    assert cli.main(command("i2cget", "0x50")) == 1
    assert (
        "earlier I2C clock response accepted 100000 Hz and INFO confirmed it"
        in capsys.readouterr().err
    )


def test_i2c_explicit_rate_is_checked_after_configuration(monkeypatch, capsys):
    class Adapter(ReportAdapter):
        selector = "adapter"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def i2c_set_clock(self, channel, rate_hz):
            result = super().i2c_set_clock(channel, rate_hz)
            self.i2c_infos[channel] = replace(self.i2c_infos[channel], clock_hz=400_000)
            return result

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = Adapter(i2c_info=info)
    monkeypatch.setattr(cli, "open_adapter", lambda *args, **kwargs: adapter)

    assert cli.main(command("i2cget", "0x50")) == 1
    assert adapter.commands == [0x21]
    error = capsys.readouterr().err
    assert "rate does not match current INFO" in error
    assert "earlier I2C clock response accepted 100000 Hz and INFO confirmed it" in error


def test_i2c_transport_failure_reports_unknown_completion(monkeypatch, capsys):
    channel = FakeI2cChannel()
    channel.response = TransportError("invalid response")
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: FakeAdapter(i2c=channel))
    assert cli.main(command("i2cget", "0x50")) == 1
    assert "completion unknown" in capsys.readouterr().err
    assert len(channel.calls) == 1
    assert channel.invalidated == 1


def test_i2c_internal_status_reports_unknown_outcome(monkeypatch, capsys):
    channel = FakeI2cChannel()
    channel.response = DeviceError(0x15, 1, b"")
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: FakeAdapter(i2c=channel))
    assert cli.main(command("i2cget", "0x50", "0x10")) == 1
    error = capsys.readouterr().err
    assert "device error" in error and "0x15" in error and "outcome unknown" in error
    assert "write count 1" in error and "read count 0" in error
    assert len(channel.calls) == 1


def test_i2c_reports_unknown_completion_and_cleanup_failure(monkeypatch, capsys):
    channel = FakeI2cChannel()
    channel.response = CompletionUnknownError("timeout")
    adapter = FakeAdapter(i2c=channel)

    def fail_close():
        raise OSError("close failed")

    monkeypatch.setattr(channel, "close", fail_close)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    assert cli.main(command("i2ctransfer", "w1@0x50", "0x10", "r2")) == 1
    error = capsys.readouterr().err
    assert "completion unknown" in error
    assert "cleanup failed (OSError)" in error
    assert len(channel.calls) == 1


def test_i2c_error_reports_channel_status_and_status_check_failure(monkeypatch, capsys):
    channel = FakeI2cChannel()
    failure = CompletionUnknownError("timeout")
    identity = DeviceIdentity.from_report(identity_report())
    failure.channel_info = replace(I2cInfo.from_report(identity, 0, i2c_info_report()), state=1)
    status_error = OSError("status read failed")
    status_error._ohbp_status_check_failure = True
    failure.cleanup_errors = (status_error,)
    channel.response = failure
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: FakeAdapter(i2c=channel))
    assert cli.main(command("i2cget", "0x50")) == 1
    output = capsys.readouterr().err
    assert "completion unknown" in output
    assert "channel state: inhibited" in output
    assert "ohbp device reset" in output
    assert "outstanding traffic" in output
    assert "status check failed (OSError)" in output
    assert len(channel.calls) == 1


@pytest.mark.parametrize(
    ("tool", "option", "arguments"),
    [
        ("i2cget", "-f", ["0x50"]),
        ("i2cget", "-a", ["0x50"]),
        ("i2cset", "-r", ["0x50", "0x10", "0x20"]),
        ("i2cset", "-m", ["0x50", "0x10", "0x20"]),
        ("i2ctransfer", "-b", ["r1@0x50"]),
    ],
)
def test_unsupported_options_are_rejected(monkeypatch, tool, option, arguments):
    monkeypatch.setattr(
        cli, "open_adapter", lambda selector, **kwargs: pytest.fail("unsupported option opened HID")
    )
    args = command(tool, *arguments)
    args.insert(args.index("-y"), option)
    with pytest.raises(SystemExit) as exc:
        cli.main(args)
    assert exc.value.code == 2
