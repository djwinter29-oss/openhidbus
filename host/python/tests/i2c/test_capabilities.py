import pytest

from openhidbus.i2c.capabilities import I2cCapabilities


@pytest.mark.parametrize(
    "args",
    [
        (0, 1, 14),
        (1, 5, 14),
        (1, 1, 13),
        (1, 1, 1023),
        (True, 1, 14),
        (1, 1.5, 14),
        (1, 1, True),
    ],
)
def test_invalid_capability_limits(args):
    with pytest.raises(ValueError):
        I2cCapabilities(*args)
