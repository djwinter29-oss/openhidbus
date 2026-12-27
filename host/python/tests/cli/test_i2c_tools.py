import io

import pytest

from openhidbus import CompletionUnknownError, DeviceError, TransportError
from openhidbus.cli import app as cli
from tests.cli.fakes import FakeAdapter
from tests.i2c.fakes import FakeI2cChannel


def command(tool, *args):
    return [
        tool, "--device", "adapter", "--reset-usb-on-start", "-y", "0", *args
    ]


@pytest.mark.parametrize(("tool", "arguments", "call", "output"), [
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
])
def test_i2c_tools_syntax_executes_one_transaction(monkeypatch, capsys, tool, arguments, call, output):
    channel = FakeI2cChannel()
    adapter = FakeAdapter(i2c=channel)
    seen = []
    monkeypatch.setattr(
        cli, "open_adapter", lambda selector, **kwargs: seen.append(selector) or adapter
    )
    assert cli.main(command(tool, *arguments)) == 0
    captured = capsys.readouterr()
    assert captured.out == output
    assert captured.err == ""
    assert seen == ["adapter"]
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
    args = ["i2cget", "--reset-usb-on-start", "-y", "0", "0x50"]
    assert cli.main(args) == 0
    assert capsys.readouterr().out == "0x00\n"
    assert seen == [None]
    assert channel.calls == [(0x50, b"", 1)]


@pytest.mark.parametrize(("tool", "arguments"), [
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
    ("i2ctransfer", ["r1013@0x50"]),
    ("i2ctransfer", ["r1@0x50", "w1", "0x10"]),
    ("i2ctransfer", ["w1@0x50", "0x10", "r1@0x51"]),
    ("i2ctransfer", ["w1@0x50", "0x10", "r1", "r1"]),
])
def test_invalid_or_unrepresentable_requests_never_open(monkeypatch, capsys, tool, arguments):
    monkeypatch.setattr(
        cli, "open_adapter", lambda selector, **kwargs: pytest.fail("invalid request opened HID")
    )
    assert cli.main(command(tool, *arguments)) == 1
    assert capsys.readouterr().err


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
    assert "every adapter interface" in warning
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


@pytest.mark.parametrize(("tool", "option", "arguments"), [
    ("i2cget", "-f", ["0x50"]),
    ("i2cget", "-a", ["0x50"]),
    ("i2cset", "-r", ["0x50", "0x10", "0x20"]),
    ("i2cset", "-m", ["0x50", "0x10", "0x20"]),
    ("i2ctransfer", "-b", ["r1@0x50"]),
])
def test_unsupported_options_are_rejected(monkeypatch, tool, option, arguments):
    monkeypatch.setattr(
        cli, "open_adapter", lambda selector, **kwargs: pytest.fail("unsupported option opened HID")
    )
    args = command(tool, *arguments)
    args.insert(args.index("-y"), option)
    with pytest.raises(SystemExit) as exc:
        cli.main(args)
    assert exc.value.code == 2


def test_i2ctransfer_advertised_limit_is_enforced(monkeypatch, capsys):
    channel = FakeI2cChannel()
    adapter = FakeAdapter(i2c=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    assert cli.main(command("i2ctransfer", "r33@0x50")) == 1
    assert "limit" in capsys.readouterr().err
    assert not channel.calls and channel.closed == 1
