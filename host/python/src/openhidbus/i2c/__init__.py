"""I²C channel abstractions and SMBus-style API."""

from .capabilities import I2cCapabilities
from .channel import I2cChannel
from .message import I2cMessage
from .smbus import SMBus

i2c_msg = I2cMessage

__all__ = ["I2cCapabilities", "I2cChannel", "I2cMessage", "SMBus", "i2c_msg"]
