from openhidbus import CompletionUnknownError
from openhidbus.cli import app as cli
from tests.i2c.fakes import FakeI2cChannel


def arguments(operation):
    return [
        "--backend", "fake:open", "i2c", operation,
        "--device", "adapter", "--channel", "0", "--address", "0x50",
    ]


def test_cli_write_read_uses_library_once_and_closes(monkeypatch, capsys):
    channel = FakeI2cChannel()
    seen = []
    monkeypatch.setattr(cli, "_load_factory", lambda spec: lambda dev, idx: seen.append((dev, idx)) or channel)
    assert cli.main(arguments("write-read") + ["--data", "10ab", "--length", "2"]) == 0
    assert capsys.readouterr().out == "0001\n"
    assert seen == [("adapter", 0)]
    assert channel.calls == [(0x50, b"\x10\xab", 2)]
    assert channel.closed == 1


def test_cli_reports_uncertain_completion_without_retry(monkeypatch, capsys):
    channel = FakeI2cChannel()
    channel.response = CompletionUnknownError("completion unknown")
    monkeypatch.setattr(cli, "_load_factory", lambda spec: lambda dev, idx: channel)
    assert cli.main(arguments("write") + ["--data", "aa"]) == 1
    assert "completion unknown" in capsys.readouterr().err
    assert channel.calls == [(0x50, b"\xaa", 0)]
    assert channel.closed == 1


def test_cli_capability_error_does_not_transfer(monkeypatch, capsys):
    channel = FakeI2cChannel(write_read=False)
    monkeypatch.setattr(cli, "_load_factory", lambda spec: lambda dev, idx: channel)
    assert cli.main(arguments("write-read") + ["--data", "aa", "--length", "1"]) == 1
    assert "not supported" in capsys.readouterr().err
    assert channel.calls == []
