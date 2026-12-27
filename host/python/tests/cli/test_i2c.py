from openhidbus import CompletionUnknownError
from openhidbus.cli import app as cli
from tests.cli.fakes import FakeAdapter
from tests.i2c.fakes import FakeI2cChannel


def arguments(operation):
    return [
        "i2c", operation,
        "--device", "adapter", "--channel", "0", "--address", "0x50",
    ]


def test_cli_write_read_uses_library_once_and_closes(monkeypatch, capsys):
    channel = FakeI2cChannel()
    adapter = FakeAdapter(i2c=channel)
    seen = []
    monkeypatch.setattr(
        cli, "open_adapter", lambda selector: seen.append(selector) or adapter
    )
    assert cli.main(arguments("write-read") + ["--data", "10ab", "--length", "2"]) == 0
    assert capsys.readouterr().out == "0001\n"
    assert seen == ["adapter"]
    assert channel.calls == [(0x50, b"\x10\xab", 2)]
    assert channel.closed == 1
    assert adapter.closed == 1


def test_cli_reports_uncertain_completion_without_retry(monkeypatch, capsys):
    channel = FakeI2cChannel()
    channel.response = CompletionUnknownError("completion unknown")
    adapter = FakeAdapter(i2c=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda selector: adapter)
    assert cli.main(arguments("write") + ["--data", "aa"]) == 1
    assert "completion unknown" in capsys.readouterr().err
    assert channel.calls == [(0x50, b"\xaa", 0)]
    assert channel.closed == 1


def test_cli_capability_error_does_not_transfer(monkeypatch, capsys):
    channel = FakeI2cChannel(write_read=False)
    adapter = FakeAdapter(i2c=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda selector: adapter)
    assert cli.main(arguments("write-read") + ["--data", "aa", "--length", "1"]) == 1
    assert "not supported" in capsys.readouterr().err
    assert channel.calls == []
