from dataclasses import replace

import pytest

from openhidbus import CompletionUnknownError, DeviceError, TransportError
from openhidbus.cli import app as cli
from openhidbus.spi import SpiTransferResult
from tests.cli.fakes import FakeAdapter
from tests.spi.fakes import FakeSpiChannel


def command(*extra):
    return [
        "spidev_test", "-D", "adapter", "--history", "unverified", "--channel", "0", "--cs", "0",
        "--spi-cs-polarity-mask", "0", "--no-external-selects", "0",
        "-s", "500000",
        "-p", r"\x9f\x00", *extra,
    ]


@pytest.mark.parametrize(("flags", "mode"), [
    ([], 0),
    (["-H"], 1),
    (["-O"], 2),
    (["-H", "-O"], 3),
    (["--mode", "2"], 2),
])
def test_spidev_test_one_exchange_with_requested_mode(monkeypatch, capsys, flags, mode):
    channel = FakeSpiChannel()
    channel.capabilities = replace(channel.capabilities, modes=0b1111)
    adapter = FakeAdapter(spi=channel)
    seen = []
    monkeypatch.setattr(
        cli, "open_adapter",
        lambda selector, **kwargs: seen.append((selector, kwargs)) or adapter,
    )
    assert cli.main(command(*flags)) == 0
    result = capsys.readouterr()
    assert result.out == "0001\n"
    assert "session history is unverified" in result.err
    assert result.err.endswith("clock_hz: 500000\n")
    assert seen == [("adapter", {"unverified_bus_io": True})]
    assert channel.calls == [(0, mode, False, False, 500_000, b"\x9f\x00", 2)]
    assert channel.closed == 1


def test_spidev_test_long_options_verbose_and_payload(monkeypatch, capsys):
    channel = FakeSpiChannel()
    adapter = FakeAdapter(spi=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    args = [
        "spidev_test", "--device", "adapter", "--history", "unverified",
        "--spi-cs-polarity-mask", "2", "--no-external-selects", "0",
        "--channel", "0", "--cs", "1", "--speed", "500000",
        "-p", r"A\x00\xff", "--cpha", "--cpol", "--lsb", "--cs-high",
        "--bpw", "8", "--delay", "0", "--word-delay", "0", "--verbose",
    ]
    assert cli.main(args) == 0
    result = capsys.readouterr()
    assert result.out == "TX | 41 00 FF\nRX | 00 01 02\n"
    assert "session history is unverified" in result.err
    assert result.err.endswith("clock_hz: 500000\n")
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


@pytest.mark.parametrize("option", ["--spi-cs-polarity-mask", "--no-external-selects"])
def test_spi_requires_board_safety_before_open(monkeypatch, capsys, option):
    monkeypatch.setattr(
        cli, "open_adapter", lambda *args, **kwargs: pytest.fail("opened HID")
    )
    args = command()
    index = args.index(option)
    del args[index:index + 2]
    assert cli.main(args) == 1
    assert option in capsys.readouterr().err


@pytest.mark.parametrize(("flag", "value"), [
    ("-b", "16"), ("-d", "1"), ("-w", "1"), ("--mode", "4"),
])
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


@pytest.mark.parametrize("option", ["--channel", "--cs", "-s", "-p"])
def test_selection_and_payload_are_explicit(option):
    args = command()
    index = args.index(option)
    del args[index:index + 2]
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
    assert "limits" in capsys.readouterr().err
    assert not channel.calls and channel.closed == 1


@pytest.mark.parametrize("response", [
    CompletionUnknownError("timeout"),
    DeviceError(0x14, 1, b"\xff"),
])
def test_failures_are_reported_without_retry(monkeypatch, capsys, response):
    channel = FakeSpiChannel()
    channel.response = response
    adapter = FakeAdapter(spi=channel)
    monkeypatch.setattr(cli, "open_adapter", lambda selector, **kwargs: adapter)
    assert cli.main(command()) == 1
    result = capsys.readouterr()
    assert ("completion unknown" if isinstance(response, CompletionUnknownError) else "device error") in result.err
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
