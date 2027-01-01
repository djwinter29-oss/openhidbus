# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

import io
from dataclasses import replace
from types import SimpleNamespace

import pytest

from openhidbus import CompletionUnknownError, DeviceError, TransportError
from openhidbus.cli import app as cli
from openhidbus.ohbp.spi_commands import SpiTransferResult
from openhidbus.ohbp.spi_info import SpiInfo
from tests.backend.channel_fakes import ReportAdapter, _identity
from tests.cli.fakes import FakeAdapter
from tests.fixtures import spi_info_report
from tests.spi.fakes import FakeSpiChannel


def command(*extra):
    return [
        "spidev_test",
        "-y",
        "-D",
        "adapter",
        "--channel",
        "0",
        "--cs",
        "0",
        "--spi-cs-polarity-mask",
        "0",
        "--no-external-selects",
        "0",
        "-s",
        "500000",
        "-p",
        r"\x9f\x00",
        *extra,
    ]


def test_spi_uses_reported_clock_when_speed_is_omitted(monkeypatch, capsys):
    channel = FakeSpiChannel()
    adapter = FakeAdapter(spi=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda *args, **kwargs: adapter)
    monkeypatch.setattr(
        adapter,
        "get_spi_info",
        lambda index: SimpleNamespace(clock_hz=200_000, capabilities=channel.capabilities),
    )
    args = command()
    index = args.index("-s")
    del args[index : index + 2]
    assert cli.main(args) == 0
    assert channel.calls[0][4] is None
    error = capsys.readouterr().err
    assert "clock_hz:" in error
    assert "reported SPI clock" not in error


def test_spi_three_wire_profile_is_explicitly_reconfigured(monkeypatch, capsys):
    class Adapter(ReportAdapter):
        selector = "adapter"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

    info = SpiInfo.from_report(_identity(), 0, spi_info_report())
    info = replace(info, state=0, settings=2, capabilities=replace(info.capabilities, cs_high=0))
    adapter = Adapter(spi_info=info)
    monkeypatch.setattr(cli, "open_adapter", lambda *args, **kwargs: adapter)

    assert cli.main(command()) == 0
    error = capsys.readouterr().err
    assert "three-wire" not in error
    assert "completion unknown" not in error
    assert adapter.commands == [0x43, 0x41, 0x40]


def test_spi_reports_confirmed_configuration_before_later_failure(monkeypatch, capsys):
    channel = FakeSpiChannel()
    error = DeviceError(9, 0)
    error.bus_operation_not_submitted = True
    channel.response = error
    monkeypatch.setattr(cli, "open_adapter", lambda *args, **kwargs: FakeAdapter(spi=channel))

    assert cli.main(command()) == 1
    output = capsys.readouterr().err
    assert "earlier SPI configuration response was accepted and INFO confirmed" in output
    assert "requested bus operation was not submitted" in output
    assert "RESOURCE_BUSY" in output


def test_spi_reports_confirmed_clock_before_later_failure(monkeypatch, capsys):
    channel = FakeSpiChannel()
    error = DeviceError(9, 0)
    channel.response = error
    monkeypatch.setattr(cli, "open_adapter", lambda *args, **kwargs: FakeAdapter(spi=channel))

    assert cli.main(command()) == 1
    output = capsys.readouterr().err
    assert "earlier SPI clock response accepted 500000 Hz and INFO confirmed it" in output
    assert "RESOURCE_BUSY" in output


def test_spi_explicit_ceiling_is_checked_after_configuration(monkeypatch, capsys):
    class Adapter(ReportAdapter):
        selector = "adapter"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def spi_set_clock(self, channel, ceiling_hz):
            result = super().spi_set_clock(channel, ceiling_hz)
            self.spi_infos[channel] = replace(self.spi_infos[channel], clock_hz=1_000_000)
            return result

    info = SpiInfo.from_report(_identity(), 0, spi_info_report())
    info = replace(info, state=0, capabilities=replace(info.capabilities, cs_high=0))
    adapter = Adapter(spi_info=info)
    monkeypatch.setattr(cli, "open_adapter", lambda *args, **kwargs: adapter)

    assert cli.main(command()) == 1
    assert adapter.commands == [0x43, 0x41]
    error = capsys.readouterr().err
    assert "clock exceeds requested ceiling" in error
    assert "earlier SPI clock response accepted 500000 Hz and INFO confirmed it" in error
    assert "earlier SPI configuration response was accepted and INFO confirmed" in error


@pytest.mark.parametrize("state", [0, 3])
def test_spi_uses_reported_clock_before_exchange(monkeypatch, capsys, state):
    class Adapter(ReportAdapter):
        selector = "adapter"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=state, settings=0)
    adapter = Adapter(spi_info=info)
    monkeypatch.setattr(cli, "open_adapter", lambda *args, **kwargs: adapter)
    assert (
        cli.main(
            [
                "spidev_test",
                "-y",
                "--channel",
                "0",
                "--cs",
                "0",
                "--spi-cs-polarity-mask",
                "2",
                "--no-external-selects",
                "0",
                "--speed",
                "1000000",
                "-p",
                "x",
            ]
        )
        == 0
    )
    assert adapter.commands == [0x43, 0x41, 0x40]
    assert adapter.spi_infos[0].clock_hz == 1_000_000
    assert adapter.spi_infos[0].word_delay_us == 0
    assert adapter.spi_infos[0].post_transfer_delay_us == 0
    assert "session history is unverified" not in capsys.readouterr().err


def test_spi_unavailable_reported_clock_prevents_bus_work(monkeypatch, capsys):
    channel = FakeSpiChannel()
    adapter = FakeAdapter(spi=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda *args, **kwargs: adapter)

    def invalid_info(*args):
        raise ValueError("invalid SPI INFO")

    monkeypatch.setattr(adapter, "get_spi_info", invalid_info)
    args = command()
    index = args.index("-s")
    del args[index : index + 2]
    assert cli.main(args) == 1
    assert "invalid SPI INFO" in capsys.readouterr().err
    assert not channel.calls
    assert adapter.closed == 1


def test_repeated_spi_speed_is_rejected_before_open(monkeypatch):
    monkeypatch.setattr(cli, "open_adapter", lambda *args, **kwargs: pytest.fail("opened HID"))
    with pytest.raises(SystemExit) as exc:
        cli.main([*command(), "--speed", "200000"])
    assert exc.value.code == 2


@pytest.mark.parametrize(
    ("flags", "mode"),
    [
        ([], 0),
        (["-H"], 1),
        (["-O"], 2),
        (["-H", "-O"], 3),
        (["--mode", "2"], 2),
    ],
)
def test_spidev_test_one_exchange_with_requested_mode(monkeypatch, capsys, flags, mode):
    channel = FakeSpiChannel()
    channel.capabilities = replace(channel.capabilities, modes=0b1111)
    adapter = FakeAdapter(spi=channel)
    seen = []
    monkeypatch.setattr(
        cli,
        "open_adapter",
        lambda selector, **kwargs: seen.append((selector, kwargs)) or adapter,
    )
    assert cli.main(command(*flags)) == 0
    result = capsys.readouterr()
    assert result.out == "0001\n"
    assert result.err == "clock_hz: 500000\n"
    assert seen == [("adapter", {"bus_io": True})]
    assert channel.calls == [(0, mode, False, False, 500_000, b"\x9f\x00", 2)]
    assert channel.closed == 1


def test_spidev_test_long_options_verbose_and_payload(monkeypatch, capsys):
    channel = FakeSpiChannel()
    adapter = FakeAdapter(spi=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    args = [
        "spidev_test",
        "-y",
        "--device",
        "adapter",
        "--spi-cs-polarity-mask",
        "2",
        "--no-external-selects",
        "0",
        "--channel",
        "0",
        "--cs",
        "1",
        "--speed",
        "500000",
        "-p",
        r"A\x00\xff",
        "--cpha",
        "--cpol",
        "--lsb",
        "--cs-high",
        "--bpw",
        "8",
        "--delay",
        "0",
        "--word-delay",
        "0",
        "--verbose",
    ]
    assert cli.main(args) == 0
    result = capsys.readouterr()
    assert result.out == "TX | 41 00 FF\nRX | 00 01 02\n"
    assert result.err == "clock_hz: 500000\n"
    assert channel.calls == [(1, 3, True, True, 500_000, b"A\x00\xff", 3)]


def test_spi_payload_encodes_literal_unicode_as_utf8(monkeypatch):
    channel = FakeSpiChannel()
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: FakeAdapter(spi=channel))
    args = command()
    args[args.index("-p") + 1] = "Aé\\xff"
    assert cli.main(args) == 0
    assert channel.calls[0][-2] == b"A\xc3\xa9\xff"


def test_spi_payload_rejects_unpaired_surrogate_before_open(monkeypatch):
    monkeypatch.setattr(cli, "open_adapter", lambda *args, **kwargs: pytest.fail("opened HID"))
    args = command()
    args[args.index("-p") + 1] = "\udcff"
    with pytest.raises(SystemExit) as exc:
        cli.main(args)
    assert exc.value.code == 2


def test_spi_failed_exchange_prints_reliable_partial_data(monkeypatch, capsys):
    channel = FakeSpiChannel()
    channel.response = DeviceError(0x13, 1, b"\xa5")
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: FakeAdapter(spi=channel))
    assert cli.main(command()) == 1
    result = capsys.readouterr()
    assert result.out == "0xa5\n"
    assert "partial read data from failed operation" in result.err
    assert "write count 1" in result.err


def test_spi_interruption_prints_reconciled_partial_data(monkeypatch, capsys):
    channel = FakeSpiChannel()
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: FakeAdapter(spi=channel))

    def interrupt(*args, **kwargs):
        error = KeyboardInterrupt()
        error.request_result = SpiTransferResult(0x13, 1, b"\xa5")
        raise error

    monkeypatch.setattr(cli.SpiDev, "xfer2", interrupt)
    assert cli.main(command()) == 130
    result = capsys.readouterr()
    assert result.out == "0xa5\n"
    assert "partial read data from interrupted operation" in result.err
    assert "status 0x13" in result.err


def test_spi_interrupted_internal_result_reports_recovery_guidance(monkeypatch, capsys):
    channel = FakeSpiChannel()
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: FakeAdapter(spi=channel))

    def interrupt(*args, **kwargs):
        error = KeyboardInterrupt()
        error.request_result = SpiTransferResult(0x15, 0, b"")
        raise error

    monkeypatch.setattr(cli.SpiDev, "xfer2", interrupt)
    assert cli.main(command()) == 130
    error = capsys.readouterr().err
    assert "status 0x15" in error
    assert "stop using the channel" in error
    assert "ohbp device reset" in error


@pytest.mark.parametrize("option", ["--spi-cs-polarity-mask", "--no-external-selects"])
def test_spi_requires_board_safety_before_open(monkeypatch, capsys, option):
    monkeypatch.setattr(cli, "open_adapter", lambda *args, **kwargs: pytest.fail("opened HID"))
    args = command()
    index = args.index(option)
    del args[index : index + 2]
    assert cli.main(args) == 1
    error = capsys.readouterr().err
    assert option in error
    if option == "--spi-cs-polarity-mask":
        assert "ohbp device info" in error


@pytest.mark.parametrize(
    ("flag", "value"),
    [
        ("-b", "16"),
        ("-d", "1"),
        ("-w", "1"),
        ("--mode", "4"),
    ],
)
def test_invalid_settings_rejected_before_opening_adapter(monkeypatch, capsys, flag, value):
    monkeypatch.setattr(
        cli, "open_adapter", lambda selector, **kwargs: pytest.fail("invalid operation opened HID")
    )
    assert cli.main(command(flag, value)) == 1
    assert "supported" in capsys.readouterr().err or flag == "--mode"


def test_explicit_mode_cannot_conflict_with_phase_flags(monkeypatch, capsys):
    monkeypatch.setattr(
        cli, "open_adapter", lambda selector, **kwargs: pytest.fail("conflicting mode opened HID")
    )
    assert cli.main(command("--mode", "0", "-H")) == 1
    assert "cannot be combined" in capsys.readouterr().err


@pytest.mark.parametrize("payload", ["", r"\x", r"\x0", r"\xzz"])
def test_invalid_payload_rejected_before_opening_adapter(monkeypatch, payload):
    monkeypatch.setattr(
        cli, "open_adapter", lambda selector, **kwargs: pytest.fail("invalid payload opened HID")
    )
    args = command()
    args[args.index("-p") + 1] = payload
    with pytest.raises(SystemExit) as exc:
        cli.main(args)
    assert exc.value.code == 2


@pytest.mark.parametrize("option", ["-l", "-N", "-3", "-R", "-M", "-2", "-4", "-8", "-x"])
def test_unsupported_options_are_rejected(monkeypatch, option):
    monkeypatch.setattr(
        cli, "open_adapter", lambda selector, **kwargs: pytest.fail("unsupported option opened HID")
    )
    with pytest.raises(SystemExit) as exc:
        cli.main(command(option))
    assert exc.value.code == 2


@pytest.mark.parametrize("option", ["--channel", "--cs", "-p"])
def test_selection_and_payload_are_explicit(option):
    args = command()
    index = args.index(option)
    del args[index : index + 2]
    with pytest.raises(SystemExit) as exc:
        cli.main(args)
    assert exc.value.code == 2


def test_unsupported_capability_closes_without_exchange(monkeypatch, capsys):
    channel = FakeSpiChannel()
    adapter = FakeAdapter(spi=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    assert cli.main(command("-O")) == 1
    assert "not supported" in capsys.readouterr().err
    assert not channel.calls and channel.closed == 1


def test_invalid_select_closes_channel(monkeypatch, capsys):
    channel = FakeSpiChannel()
    adapter = FakeAdapter(spi=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    args = command()
    args[args.index("--cs") + 1] = "3"
    assert cli.main(args) == 1
    assert "chip select" in capsys.readouterr().err
    assert not channel.calls and channel.closed == 1


def test_invalid_select_and_close_failure_are_both_reported(monkeypatch, capsys):
    channel = FakeSpiChannel()
    adapter = FakeAdapter(spi=channel)

    def fail_close():
        raise OSError("close failed")

    monkeypatch.setattr(channel, "close", fail_close)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    args = command()
    args[args.index("--cs") + 1] = "3"
    assert cli.main(args) == 1
    error = capsys.readouterr().err
    assert "chip select" in error
    assert "cleanup failed (OSError)" in error
    assert not channel.calls


def test_oversized_payload_is_not_split(monkeypatch, capsys):
    channel = FakeSpiChannel()
    adapter = FakeAdapter(spi=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    args = command()
    args[args.index("-p") + 1] = "123456789"
    assert cli.main(args) == 1
    assert "SPI write is 9 bytes, above the channel's max_write of 8 bytes" in (
        capsys.readouterr().err
    )
    assert not channel.calls and channel.closed == 1


@pytest.mark.parametrize(
    "response",
    [
        CompletionUnknownError("timeout"),
        DeviceError(0x14, 1, b"\xff"),
    ],
)
def test_failures_are_reported_without_retry(monkeypatch, capsys, response):
    channel = FakeSpiChannel()
    channel.response = response
    adapter = FakeAdapter(spi=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    assert cli.main(command()) == 1
    result = capsys.readouterr()
    assert (
        "completion unknown" if isinstance(response, CompletionUnknownError) else "device error"
    ) in result.err
    assert result.out == ("" if isinstance(response, CompletionUnknownError) else "0xff\n")
    assert len(channel.calls) == 1 and channel.closed == 1


def test_spi_transport_failure_reports_unknown_completion(monkeypatch, capsys):
    channel = FakeSpiChannel()
    channel.response = TransportError("invalid response")
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: FakeAdapter(spi=channel))
    assert cli.main(command()) == 1
    assert "completion unknown" in capsys.readouterr().err
    assert len(channel.calls) == 1
    assert channel.invalidated == 1


def test_spi_internal_status_reports_unknown_outcome(monkeypatch, capsys):
    channel = FakeSpiChannel()
    channel.response = DeviceError(0x15, 1, b"\xff")
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: FakeAdapter(spi=channel))
    assert cli.main(command()) == 1
    error = capsys.readouterr().err
    assert "device error" in error and "0x15" in error and "outcome unknown" in error
    assert "write count 1" in error and "read count 1" in error
    assert len(channel.calls) == 1


@pytest.mark.parametrize("answer", ["n\n", ""])
def test_spi_confirmation_declined_before_open(monkeypatch, capsys, answer):
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO(answer))
    monkeypatch.setattr(
        cli, "open_adapter", lambda *args, **kwargs: pytest.fail("declined exchange opened HID")
    )
    args = command()
    args.remove("-y")
    assert cli.main(args) == 1
    error = capsys.readouterr().err
    assert "may alter the selected device" in error
    assert "Aborted" in error


def test_spi_confirmation_accepted(monkeypatch, capsys):
    channel = FakeSpiChannel()
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO("y\n"))
    monkeypatch.setattr(cli, "open_adapter", lambda *args, **kwargs: FakeAdapter(spi=channel))
    args = command()
    args.remove("-y")
    assert cli.main(args) == 0
    assert "WARNING" in capsys.readouterr().err
    assert len(channel.calls) == 1
