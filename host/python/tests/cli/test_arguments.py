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
