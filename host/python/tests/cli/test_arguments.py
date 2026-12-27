import pytest

from openhidbus.cli.app import main
from openhidbus.cli.arguments import _parser
from tests.transport.fakes import install_fake_hid


@pytest.mark.parametrize("family", ["i2c", "spi"])
def test_cli_rejects_removed_legacy_commands(family):
    with pytest.raises(SystemExit) as exc:
        main([family, "--help"])
    assert exc.value.code == 2


def test_cli_rejects_removed_backend_factory_option():
    with pytest.raises(SystemExit) as exc:
        main([
            "i2cget", "--backend", "module:factory", "--device", "d",
            "-y", "0", "0x50",
        ])
    assert exc.value.code == 2


def test_i2c_tool_accepts_unique_adapter_default():
    args = _parser().parse_args(["i2cget", "-y", "0", "0x50", "0x10"])
    assert args.device is None


@pytest.mark.parametrize("command", ["i2cget", "i2cdetect", "spidev_test"])
def test_bus_help_explains_explicit_reset(command, capsys):
    with pytest.raises(SystemExit) as exc:
        main([command, "--help"])

    assert exc.value.code == 0
    help_text = " ".join(capsys.readouterr().out.split())
    assert "explicit adapter-wide USB reset" in help_text
    assert "--reset-usb-on-start" in help_text


@pytest.mark.parametrize("arguments", [
    ["i2cget", "-y", "0", "0x50"],
    ["i2cset", "-y", "0", "0x50", "0x10"],
    ["i2ctransfer", "-y", "0", "r1@0x50"],
    ["i2cdetect", "-y", "0"],
    ["spidev_test", "--channel", "0", "--cs", "0", "-s", "100000", "-p", "x"],
])
def test_bus_command_requires_explicit_reset_before_open(monkeypatch, capsys, arguments):
    from openhidbus.cli import app

    monkeypatch.setattr(
        app, "open_adapter", lambda *args, **kwargs: pytest.fail("opened HID")
    )
    assert main(arguments) == 1
    assert "--reset-usb-on-start" in capsys.readouterr().err


def test_i2cdetect_defaults_to_write_probes_and_legal_address_range():
    args = _parser().parse_args(["i2cdetect", "0"])
    assert args.probe_mode == "write"
    assert args.start_address == 0x08
    assert args.end_address == 0x77


def test_device_info_reads_capabilities_without_bus_output(monkeypatch, capsys):
    module = install_fake_hid(monkeypatch)
    assert main(["device", "info"]) == 0
    result = capsys.readouterr()
    assert "protocol: 1" in result.out
    assert "I2C 0" in result.out
    assert "SPI 0" in result.out
    assert "cs_count:" in result.out
    assert module.handle.output == []
    assert module.handle.closed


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
    assert "no OHBP HID interfaces" in capsys.readouterr().err


@pytest.mark.parametrize(
    "args",
    [
        ["i2cget", "--simulator", "1234", "-y", "0", "0x50"],
        [
            "spidev_test", "--simulator", "1234", "--channel", "0",
            "--cs", "0", "-s", "100000", "-p", "x",
        ],
    ],
)
def test_cli_rejects_simulator_option(args):
    with pytest.raises(SystemExit) as exc:
        _parser().parse_args(args)
    assert exc.value.code == 2
