# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

import errno
import io
import sys
import threading
import time
from concurrent.futures import Future

import pytest

import openhidbus
from openhidbus import DeviceError
from openhidbus.cli.app import main
from tests.adapter.runtime.fakes import install_fake_hid
from tests.cli.fakes import FakeAdapter
from tests.i2c.fakes import FakeI2cChannel
from tests.spi.fakes import FakeSpiChannel


@pytest.mark.parametrize("command", ["i2cget", "i2cdetect", "spidev_test"])
def test_bus_help_has_no_history_or_usb_reset_option(command, capsys):
    with pytest.raises(SystemExit) as exc:
        main([command, "--help"])

    assert exc.value.code == 0
    help_text = " ".join(capsys.readouterr().out.split())
    assert "--history" not in help_text
    assert "--reset-usb-on-start" not in help_text


def test_removed_history_option_is_rejected_before_open(monkeypatch, capsys):
    from openhidbus.cli import app

    monkeypatch.setattr(app, "open_adapter", lambda *args, **kwargs: pytest.fail("opened HID"))
    with pytest.raises(SystemExit) as exc:
        main(["i2cget", "--history", "unverified", "-y", "0", "0x50"])

    assert exc.value.code == 2
    assert "usage: ohbp i2cget" in capsys.readouterr().err


def test_version_option_prints_package_version(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])

    assert exc.value.code == 0
    assert capsys.readouterr().out == f"ohbp {openhidbus.__version__}\n"


@pytest.mark.parametrize(
    "arguments",
    [
        ["i2cget", "--i2c-rate-hz", "100000", "-y", "0", "0x50"],
        ["i2cset", "--i2c-rate-hz", "100000", "-y", "0", "0x50", "0x10"],
        ["i2ctransfer", "--i2c-rate-hz", "100000", "-y", "0", "r1@0x50"],
        [
            "i2cdetect",
            "--i2c-rate-hz",
            "100000",
            "-y",
            "0",
            "--start-address",
            "0x08",
            "--end-address",
            "0x08",
        ],
        [
            "spidev_test",
            "-y",
            "--channel",
            "0",
            "--cs",
            "0",
            "--spi-cs-polarity-mask",
            "0",
            "--no-external-selects",
            "0",
            "-s",
            "100000",
            "-p",
            "x",
        ],
    ],
)
def test_bus_command_opens_without_reset(monkeypatch, capsys, arguments):
    from openhidbus.cli import app

    adapter = FakeAdapter(i2c=FakeI2cChannel(), spi=FakeSpiChannel())
    opened = []
    monkeypatch.setattr(
        app,
        "open_adapter",
        lambda selector, **kwargs: opened.append((selector, kwargs)) or adapter,
    )
    assert main(arguments) == 0
    assert opened == [(None, {"bus_io": True})]
    expected_error = "clock_hz: 100000\n" if arguments[0] == "spidev_test" else ""
    error = capsys.readouterr().err
    assert error == expected_error
    assert adapter.closed == 1


@pytest.mark.parametrize(
    ("status", "name"),
    [
        (0x07, "BUS_BUSY"),
        (0x08, "DUPLICATE"),
        (0x13, "BUS_TIMEOUT"),
    ],
)
def test_unverified_command_reports_errors_without_retry(monkeypatch, capsys, status, name):
    from openhidbus.cli import app

    channel = FakeI2cChannel()
    channel.response = DeviceError(status, 0)
    adapter = FakeAdapter(i2c=channel)
    monkeypatch.setattr(app, "open_adapter", lambda selector, **kwargs: adapter)
    assert (
        main(
            [
                "i2cget",
                "--i2c-rate-hz",
                "100000",
                "-y",
                "0",
                "0x50",
            ]
        )
        == 1
    )
    error = capsys.readouterr().err
    assert "ohbp: device error:" in error
    assert f"status 0x{status:02x}" in error
    assert name in error
    assert len(channel.calls) == 1


@pytest.mark.parametrize(
    ("status", "guidance"),
    [
        (0x07, "inspect the bus"),
        (0x09, "shared hardware"),
        (0x0A, "ohbp device reset"),
        (0x13, "inspect the bus"),
        (0x15, "ohbp device reset"),
        (0x10, "no device acknowledged the address"),
        (0x11, "rejected a data byte"),
    ],
)
def test_bus_errors_suggest_safe_operator_action(monkeypatch, capsys, status, guidance):
    from openhidbus.cli import app

    channel = FakeI2cChannel()
    channel.response = DeviceError(status, 0)
    monkeypatch.setattr(app, "open_adapter", lambda selector, **kwargs: FakeAdapter(i2c=channel))

    assert main(["i2cget", "--i2c-rate-hz", "100000", "-y", "0", "0x50"]) == 1
    error = capsys.readouterr().err
    assert guidance in error
    if status in (0x07, 0x09, 0x10, 0x11):
        assert "reset" not in error
    assert len(channel.calls) == 1


@pytest.mark.parametrize(
    ("firmware", "expected"),
    [
        (bytes((1, 2, 3)), "1.2.3"),
        (bytes(3), "not reported"),
    ],
)
def test_device_info_reads_capabilities_without_bus_output(monkeypatch, capsys, firmware, expected):
    module = install_fake_hid(monkeypatch)
    identity = bytearray(module.handle.features[0x01])
    identity[24:27] = firmware
    module.handle.features[0x01] = bytes(identity)
    assert main(["device", "info"]) == 0
    result = capsys.readouterr()
    assert f"firmware: {expected}" in result.out
    assert "protocol:" not in result.out
    assert "  state: clock not set;" in result.out
    assert "I2C 0" in result.out
    assert "SPI 0" in result.out
    assert "cs_count:" in result.out
    assert module.handle.output == []
    assert module.handle.closed


@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        ((), "No OHBP HID interface candidates found.\n"),
        ((b"hid-a",), 'OHBP HID interface candidates:\n  "hid-a"\n'),
        (
            (b"hid-a", b"hid-b"),
            'OHBP HID interface candidates:\n  "hid-a"\n  "hid-b"\n',
        ),
    ],
)
def test_device_list_shows_selectors_without_opening_interfaces(
    monkeypatch, capsys, paths, expected
):
    module = install_fake_hid(monkeypatch, paths)

    assert main(["device", "list"]) == 0
    result = capsys.readouterr()
    assert result.out == expected
    assert result.err == ""
    assert module.opened == []


def test_device_list_selector_can_select_one_of_multiple_adapters(monkeypatch, capsys):
    module = install_fake_hid(monkeypatch, (b"hid-a", b"hid-b"))
    assert main(["device", "list"]) == 0
    assert '"hid-b"' in capsys.readouterr().out

    assert main(["device", "info", "--device", "hid-b"]) == 0
    assert module.handle.path == b"hid-b"


def test_device_paths_are_json_escaped_and_selected_literally(monkeypatch, capsys):
    module = install_fake_hid(monkeypatch, (b"bus\x1bport", b"path:6869642d61"))
    assert main(["device", "list"]) == 0
    output = capsys.readouterr().out
    assert '"bus\\u001bport"' in output
    assert "\x1b" not in output
    assert main(["device", "info", "--device", "path:6869642d61"]) == 0
    assert module.handle.path == b"path:6869642d61"
    assert main(["device", "info", "--device", "bus\x1bport"]) == 0
    assert module.handle.path == b"bus\x1bport"
    assert "\x1b" not in capsys.readouterr().out


def test_device_list_reports_enumeration_failure(monkeypatch, capsys):
    module = install_fake_hid(monkeypatch)

    def fail(*args):
        raise OSError("enumeration failed")

    monkeypatch.setattr(module, "enumerate", fail)
    assert main(["device", "list"]) == 1
    result = capsys.readouterr()
    assert result.out == ""
    assert "failed to enumerate HID interfaces: enumeration failed" in result.err
    assert "no bus operation was attempted" in result.err
    assert "prior operation" not in result.err
    assert module.opened == []


def test_discovery_timeout_does_not_recommend_reopening_before_cleanup(monkeypatch, capsys):
    from openhidbus.cli import app

    completion = Future()
    completion.set_running_or_notify_cancel()

    def fail(*args, **kwargs):
        raise openhidbus.HidDiscoveryTimeout(completion)

    monkeypatch.setattr(app, "open_adapter", fail)
    assert main(["device", "info"]) == 1
    error = capsys.readouterr().err
    assert "wait for pending cleanup before reopening" in error
    assert "then retry" not in error
    assert "reset" not in error


def test_device_info_reports_malformed_identity_as_firmware_problem(monkeypatch, capsys):
    module = install_fake_hid(monkeypatch)
    report = bytearray(module.handle.features[0x01])
    report[1] = 0
    module.handle.features[0x01] = bytes(report)
    assert main(["device", "info"]) == 1
    error = capsys.readouterr().err
    assert "transport error: invalid Device Identity signature" in error
    assert "check or update its firmware" in error
    assert "then retry" not in error


def test_device_list_reports_missing_hid_dependency(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "hid", None)
    monkeypatch.setitem(sys.modules, "hidraw", None)
    assert main(["device", "list"]) == 1
    result = capsys.readouterr()
    assert result.out == ""
    assert "check openhidbus installation" in result.err


def test_device_info_requires_selection_for_multiple_adapters(monkeypatch, capsys):
    module = install_fake_hid(monkeypatch, (b"hid-a", b"hid-b"))
    assert main(["device", "info"]) == 1
    assert "multiple OHBP adapters" in capsys.readouterr().err
    assert module.opened == []


def test_device_info_reports_invalid_channel_and_closes(monkeypatch, capsys):
    module = install_fake_hid(monkeypatch)
    report = bytearray(module.handle.features[0x20])
    report[38] = 1
    module.handle.features[0x20] = bytes(report)
    assert main(["device", "info"]) == 0
    assert "I2C 0: unavailable" in capsys.readouterr().out
    assert module.handle.output == []
    assert module.handle.closed


def test_device_info_reports_missing_adapter(monkeypatch, capsys):
    install_fake_hid(monkeypatch, ())
    assert main(["device", "info"]) == 1
    error = capsys.readouterr().err
    assert "no OHBP HID interfaces" in error
    assert "`ohbp device list` shows the available selectors" in error


@pytest.mark.parametrize("selector", ["", "hid\0a"])
def test_device_selector_must_be_a_nonempty_path(monkeypatch, capsys, selector):
    module = install_fake_hid(monkeypatch)
    with pytest.raises(SystemExit) as exc:
        main(["device", "info", "--device", selector])
    assert exc.value.code == 2
    assert "expected a nonempty HID path" in capsys.readouterr().err
    assert module.opened == []


@pytest.mark.parametrize(
    ("platform", "error"),
    [
        ("linux", BrokenPipeError(errno.EPIPE, "Broken pipe")),
        ("win32", OSError(errno.EINVAL, "Invalid argument")),
    ],
)
def test_device_list_exits_quietly_when_output_reader_leaves(monkeypatch, capsys, platform, error):
    class Closed(io.StringIO):
        def flush(self):
            raise error

    install_fake_hid(monkeypatch)
    monkeypatch.setattr(sys, "platform", platform)
    output = Closed()
    monkeypatch.setattr(sys, "stdout", output)
    assert main(["device", "list"]) == 1
    assert capsys.readouterr().err == ""
    assert sys.stdout is output


def test_output_einval_outside_windows_is_reported(monkeypatch, capsys):
    class Invalid(io.StringIO):
        def flush(self):
            raise OSError(errno.EINVAL, "Invalid argument")

    install_fake_hid(monkeypatch)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys, "stdout", Invalid())
    assert main(["device", "list"]) == 1
    assert "ohbp: cannot write output: [Errno 22] Invalid argument" in capsys.readouterr().err


def test_device_info_reports_unknown_selector_with_next_step(monkeypatch, capsys):
    install_fake_hid(monkeypatch)
    assert main(["device", "info", "--device", "/dev/absent"]) == 1
    error = capsys.readouterr().err
    assert "selected OHBP HID interface was not found" in error
    assert "`ohbp device list` shows the available selectors" in error


_RESET_WRITE = bytes((0x02, 0x01)) + bytes(62)


def test_device_reset_aborts_without_writing(monkeypatch, capsys):
    import io

    module = install_fake_hid(monkeypatch)
    monkeypatch.setattr("sys.stdin", io.StringIO("n\n"))

    assert main(["device", "reset"]) == 1
    assert "board-wide reset is safe" in capsys.readouterr().err
    assert module.opened == []


def test_device_reset_writes_once_and_confirms_return(monkeypatch, capsys):
    module = install_fake_hid(monkeypatch)

    assert main(["device", "reset", "-y"]) == 0
    result = capsys.readouterr()
    assert module.handle.feature_output == [_RESET_WRITE]
    assert module.handle.output == []
    assert "System Reset complete" in result.out
    assert "session_id: 43" in result.out
    assert module.handle.closed


def test_device_reset_reports_uncertain_write_without_retry(monkeypatch, capsys):
    module = install_fake_hid(monkeypatch)
    writes = []

    def lost(data):
        writes.append(bytes(data))
        raise OSError("write lost")

    monkeypatch.setattr(module.handle, "send_feature_report", lost)

    assert main(["device", "reset", "-y"]) == 1
    error = capsys.readouterr().err
    assert writes == [_RESET_WRITE]
    assert "may still reboot" in error
    assert "Do not repeat the reset" in error


@pytest.mark.parametrize("blocked_stage", ["write", "reopen"])
def test_device_reset_notifies_before_blocked_cleanup(monkeypatch, blocked_stage):
    from openhidbus.adapter import facade
    from openhidbus.adapter.runtime import backend as connection

    module = install_fake_hid(monkeypatch)
    entered = threading.Event()
    release = threading.Event()
    notified = threading.Event()
    results = []

    class ErrorOutput(io.StringIO):
        def write(self, text):
            written = super().write(text)
            if "manual intervention is required" in self.getvalue():
                notified.set()
            return written

    error = ErrorOutput()
    monkeypatch.setattr(sys, "stderr", error)
    if blocked_stage == "write":

        def blocked_write(data):
            module.handle.feature_output.append(bytes(data))
            entered.set()
            release.wait(5)
            return len(data)

        monkeypatch.setattr(connection, "_NATIVE_FEATURE_TIMEOUT_S", 0.05)
        monkeypatch.setattr(module.handle, "send_feature_report", blocked_write)
    else:
        reopen = facade._open_adapter_with_deadline

        def blocked_reopen(selector, *args, **kwargs):
            if module.handle.feature_output:
                entered.set()
                release.wait(5)
            return reopen(selector, *args, **kwargs)

        monkeypatch.setattr(facade, "_open_adapter_with_deadline", blocked_reopen)

    command = threading.Thread(
        target=lambda: results.append(main(["device", "reset", "-y", "--timeout", "0.1"]))
    )
    command.start()
    try:
        assert entered.wait(2)
        assert notified.wait(1)
        assert command.is_alive()
        assert module.handle.feature_output == [_RESET_WRITE]
        assert "Do not repeat" in error.getvalue()
    finally:
        release.set()
        command.join(5)
    assert not command.is_alive()
    assert results == [1]


def test_device_reset_closes_late_return_without_reporting_success(monkeypatch, capsys):
    from openhidbus.adapter import HidAdapter

    module = install_fake_hid(monkeypatch)
    closed = threading.Event()

    class LateAdapter:
        def close(self):
            closed.set()

    def late_return(self, outcome, deadline, record_failure):
        threading.Event().wait(max(0, deadline - time.monotonic()) + 0.05)
        return LateAdapter()

    monkeypatch.setattr(HidAdapter, "_recover_after_system_reset", late_return)
    assert main(["device", "reset", "-y", "--timeout", "0.1"]) == 1
    result = capsys.readouterr()
    assert closed.is_set()
    assert module.handle.feature_output == [_RESET_WRITE]
    assert "manual intervention is required" in result.err
    assert "System Reset complete" not in result.out


def test_device_reset_reports_late_cleanup_failure(monkeypatch, capsys):
    from openhidbus.adapter import HidAdapter
    from openhidbus.errors import TransportError, _attach

    module = install_fake_hid(monkeypatch)

    def failed_recovery(self, outcome, deadline, record_failure):
        threading.Event().wait(max(0, deadline - time.monotonic()) + 0.05)
        error = TransportError("late recovery failed")
        _attach(error, "cleanup_errors", (OSError("cleanup failed"),))
        raise error

    monkeypatch.setattr(HidAdapter, "_recover_after_system_reset", failed_recovery)
    assert main(["device", "reset", "-y", "--timeout", "0.1"]) == 1
    result = capsys.readouterr()
    assert module.handle.feature_output == [_RESET_WRITE]
    assert "manual intervention is required" in result.err
    assert "late cleanup failed (OSError)" in result.err
    assert "System Reset complete" not in result.out


def test_device_reset_reports_unconfirmed_return_without_retry(monkeypatch, capsys):
    module = install_fake_hid(monkeypatch)
    original = module.handle.send_feature_report

    def accepted_then_gone(data):
        written = original(data)
        module.devices = ()
        return written

    monkeypatch.setattr(module.handle, "send_feature_report", accepted_then_gone)

    assert main(["device", "reset", "-y", "--timeout", "0.1"]) == 1
    error = capsys.readouterr().err
    assert module.handle.feature_output == [_RESET_WRITE]
    assert "accepted but the restart was not confirmed" in error


@pytest.mark.parametrize("timeout", ["0", "-1", "nan", "61", "x"])
def test_device_reset_rejects_invalid_timeout(timeout, capsys):
    with pytest.raises(SystemExit) as exc:
        main(["device", "reset", "--timeout", timeout])
    assert exc.value.code == 2


def test_device_reset_rejects_return_with_prior_session_id(monkeypatch, capsys):
    module = install_fake_hid(monkeypatch)

    def reboot_keeping_session(data):
        module.handle.feature_output.append(bytes(data))
        return len(data)

    monkeypatch.setattr(module.handle, "send_feature_report", reboot_keeping_session)

    assert main(["device", "reset", "-y", "--timeout", "0.1"]) == 1
    assert "reported the prior session ID" in capsys.readouterr().err
    assert len(module.handle.feature_output) == 1
