"""Compatibility imports for the I2C host channel."""

from openhidbus.i2c.host_channel import (
    HidI2cChannel,
    I2cHidAdapter,
    open_i2c_channel,
    read_i2c_info,
)

__all__ = ["HidI2cChannel", "I2cHidAdapter", "open_i2c_channel", "read_i2c_info"]
