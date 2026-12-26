import io

import pytest

from openhidbus import CompletionUnknownError
from openhidbus.cli import app as cli
from tests.i2c.fakes import FakeI2cChannel


def command(tool, *args):
    return ["--backend", "fake:open", tool, "--device", "adapter", "-y", "0", *args]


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
    ("i2ctransfer", ["w1@0x50", "0x10", "r2@0x50"], (0x50, b"\x10", 2), "0x00 0x01\n"),
])
def test_i2c_tools_syntax_executes_one_transaction(monkeypatch, capsys, tool, arguments, call, output):
    channel = FakeI2cChannel()
    seen = []
    monkeypatch.setattr(cli, "_load_factory", lambda spec: lambda dev, idx: seen.append((dev, idx)) or channel)
    assert cli.main(command(tool, *arguments)) == 0
    captured = capsys.readouterr()
    assert captured.out == output
    assert captured.err == ""
    assert seen == [("adapter", 0)]
    assert channel.calls == [call]
    assert channel.closed == 1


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
    def unexpected_open(spec):
        pytest.fail("invalid operation loaded a provider")
    monkeypatch.setattr(cli, "_load_factory", unexpected_open)
    assert cli.main(command(tool, *arguments)) == 1
    assert capsys.readouterr().err


@pytest.mark.parametrize("answer", ["n\n", "\n", ""])
def test_confirmation_declined_before_open(monkeypatch, capsys, answer):
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO(answer))
    monkeypatch.setattr(cli, "_load_factory", lambda spec: pytest.fail("declined operation loaded a provider"))
    args = command("i2cget", "0x50", "0x10")
    args.remove("-y")
    assert cli.main(args) == 1
    assert "Aborted" in capsys.readouterr().err


def test_confirmation_accepted(monkeypatch, capsys):
    channel = FakeI2cChannel()
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO("y\n"))
    monkeypatch.setattr(cli, "_load_factory", lambda spec: lambda dev, idx: channel)
    args = command("i2cget", "0x50", "0x10")
    args.remove("-y")
    assert cli.main(args) == 0
    assert "WARNING" in capsys.readouterr().err
    assert channel.calls == [(0x50, b"\x10", 1)]


def test_unsupported_combined_transfer_fails_without_io(monkeypatch, capsys):
    channel = FakeI2cChannel(write_read=False)
    monkeypatch.setattr(cli, "_load_factory", lambda spec: lambda dev, idx: channel)
    assert cli.main(command("i2ctransfer", "w1@0x50", "0x10", "r2")) == 1
    assert "not supported" in capsys.readouterr().err
    assert channel.calls == [] and channel.closed == 1


def test_i2ctransfer_uncertain_completion_does_not_retry(monkeypatch, capsys):
    channel = FakeI2cChannel()
    channel.response = CompletionUnknownError("timeout")
    monkeypatch.setattr(cli, "_load_factory", lambda spec: lambda dev, idx: channel)
    assert cli.main(command("i2ctransfer", "w1@0x50", "0x10", "r2")) == 1
    assert "completion unknown" in capsys.readouterr().err
    assert channel.calls == [(0x50, b"\x10", 2)]
    assert channel.invalidated == 1 and channel.closed == 1


@pytest.mark.parametrize(("tool", "option", "arguments"), [
    ("i2cget", "-f", ["0x50"]),
    ("i2cget", "-a", ["0x50"]),
    ("i2cset", "-r", ["0x50", "0x10", "0x20"]),
    ("i2cset", "-m", ["0x50", "0x10", "0x20"]),
    ("i2ctransfer", "-b", ["r1@0x50"]),
])
def test_unsupported_options_are_rejected(monkeypatch, tool, option, arguments):
    monkeypatch.setattr(cli, "_load_factory", lambda spec: pytest.fail("unsupported option loaded a provider"))
    args = command(tool, *arguments)
    args.insert(args.index("-y"), option)
    with pytest.raises(SystemExit) as exc:
        cli.main(args)
    assert exc.value.code == 2


def test_i2ctransfer_advertised_limit_is_enforced(monkeypatch, capsys):
    channel = FakeI2cChannel()
    monkeypatch.setattr(cli, "_load_factory", lambda spec: lambda dev, idx: channel)
    assert cli.main(command("i2ctransfer", "r33@0x50")) == 1
    assert "limit" in capsys.readouterr().err
    assert not channel.calls and channel.closed == 1
