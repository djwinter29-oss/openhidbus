import pytest

from openhidbus import CompletionUnknownError
from openhidbus.cli import app as cli
from tests.cli.fakes import FakeAdapter
from tests.spi.fakes import FakeSpiChannel


def args():
    return [
        "spi", "transfer", "--device", "adapter",
        "--channel", "0", "--cs", "1", "--mode", "3",
        "--max-speed", "500000", "--tx", "9f00", "--lsb-first", "--cs-high",
    ]


def test_spi_cli_exchange_and_clock(monkeypatch, capsys):
    channel = FakeSpiChannel()
    adapter = FakeAdapter(spi=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda selector: adapter)
    assert cli.main(args()) == 0
    output = capsys.readouterr()
    assert output.out == "0001\n"
    assert output.err == "clock_hz: 500000\n"
    assert channel.calls == [(1, 3, True, True, 500000, b"\x9f\x00", 2)]
    assert channel.closed == 1


def test_spi_cli_capability_error_closes_without_exchange(monkeypatch, capsys):
    channel = FakeSpiChannel()
    adapter = FakeAdapter(spi=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda selector: adapter)
    command = args()
    command[command.index("--mode") + 1] = "2"
    assert cli.main(command) == 1
    assert "not supported" in capsys.readouterr().err
    assert channel.calls == [] and channel.closed == 1


def test_spi_cli_invalid_select_closes_channel(monkeypatch, capsys):
    channel = FakeSpiChannel()
    adapter = FakeAdapter(spi=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda selector: adapter)
    command = args()
    command[command.index("--cs") + 1] = "3"
    assert cli.main(command) == 1
    assert "chip select" in capsys.readouterr().err
    assert not channel.calls and channel.closed == 1


def test_spi_cli_timeout_does_not_retry(monkeypatch, capsys):
    channel = FakeSpiChannel()
    channel.response = CompletionUnknownError("timeout")
    adapter = FakeAdapter(spi=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda selector: adapter)
    assert cli.main(args()) == 1
    assert "completion unknown" in capsys.readouterr().err
    assert len(channel.calls) == 1
    assert channel.invalidated == 1 and channel.closed == 1


def test_spi_cli_uses_builtin_hid_adapter(monkeypatch, capsys):
    channel = FakeSpiChannel()
    adapter = FakeAdapter(spi=channel)
    seen = []
    monkeypatch.setattr(
        cli, "open_adapter", lambda selector: seen.append(selector) or adapter
    )
    assert cli.main(args()) == 0
    assert capsys.readouterr().out == "0001\n"
    assert seen == ["adapter"]
    assert len(channel.calls) == 1 and channel.closed == 1


@pytest.mark.parametrize("option", ["--cs", "--mode", "--max-speed", "--tx"])
def test_spi_cli_requires_explicit_settings(option):
    command = args()
    index = command.index(option)
    del command[index:index + 2]
    with pytest.raises(SystemExit) as exc:
        cli.main(command)
    assert exc.value.code == 2
