import pytest

from openhidbus.cli.app import main
from openhidbus.cli.arguments import _parser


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


@pytest.mark.parametrize("command", ["i2cget", "spidev_test"])
def test_simulator_and_hid_selectors_are_mutually_exclusive(command):
    if command == "i2cget":
        args = [command, "--device", "adapter", "--simulator", "1234", "-y", "0", "0x50"]
    else:
        args = [
            command, "-D", "adapter", "--simulator", "1234", "--channel", "0",
            "--cs", "0", "-s", "100000", "-p", "x",
        ]
    with pytest.raises(SystemExit) as exc:
        _parser().parse_args(args)
    assert exc.value.code == 2
