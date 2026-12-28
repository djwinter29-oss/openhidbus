"""I²C channel abstractions and SMBus-style API."""

from openhidbus.i2c.capabilities import I2cCapabilities
from openhidbus.i2c.channel import I2cChannel
from openhidbus.i2c.clock import I2cClock
from openhidbus.i2c.host_channel import (
    HidI2cChannel,
    I2cHidAdapter,
    open_i2c_channel,
    read_i2c_info,
)
from openhidbus.i2c.info import I2cInfo
from openhidbus.i2c.message import I2cMessage
from openhidbus.i2c.smbus import SMBus
from openhidbus.i2c.transfer import I2cTransfer, I2cTransferResult

i2c_msg = I2cMessage

__all__ = [
    "I2cCapabilities",
    "I2cChannel",
    "I2cClock",
    "HidI2cChannel",
    "I2cHidAdapter",
    "I2cInfo",
    "I2cMessage",
    "I2cTransfer",
    "I2cTransferResult",
    "SMBus",
    "open_i2c_channel",
    "read_i2c_info",
    "i2c_msg",
]
