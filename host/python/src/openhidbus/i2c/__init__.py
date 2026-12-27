"""I²C channel abstractions and SMBus-style API."""

from .capabilities import I2cCapabilities
from .channel import I2cChannel
from .clock import I2cClock
from .hid import (
    HidI2cChannel,
    I2cHidAdapter,
    open_i2c_channel,
    read_i2c_info,
)
from .info import I2cInfo
from .message import I2cMessage
from .smbus import SMBus
from .transfer import I2cTransfer, I2cTransferResult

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
