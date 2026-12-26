import pytest

from openhidbus.cli.app import main


@pytest.mark.parametrize("data", ["a", "xx", ""])
def test_cli_rejects_bad_hex_before_open(data):
    with pytest.raises(SystemExit) as exc:
        main([
            "--backend", "fake:open", "i2c", "write", "--device", "adapter",
            "--channel", "0", "--address", "0x50", "--data", data,
        ])
    assert exc.value.code == 2


def test_cli_requires_explicit_backend():
    with pytest.raises(SystemExit) as exc:
        main(["i2c", "read", "--device", "d", "--channel", "0", "--address", "0x50", "--length", "1"])
    assert exc.value.code == 2
