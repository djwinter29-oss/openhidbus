"""I²C channel abstractions and SMBus-style API."""

from .capabilities import I2cCapabilities
from .channel import I2cChannel
from .clock import I2cClock
from .message import I2cMessage
from .info import I2cInfo
from .smbus import SMBus
from .transfer import I2cTransfer, I2cTransferResult

i2c_msg = I2cMessage

__all__ = [
    "I2cCapabilities",
    "I2cChannel",
    "I2cClock",
    "I2cInfo",
    "I2cMessage",
    "I2cTransfer",
    "I2cTransferResult",
    "SMBus",
    "i2c_msg",
]
