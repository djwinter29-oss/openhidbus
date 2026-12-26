"""Hardware-independent OpenHIDBus Python host foundations."""

from .errors import (
    CompletionUnknownError,
    DeviceError,
    OpenHidBusError,
    TransportError,
    UnsupportedOperationError,
)
from .i2c import I2cCapabilities, I2cChannel, I2cMessage, SMBus, i2c_msg
from .protocol.i2c import I2cInfo
from .protocol.identity import DeviceIdentity
from .spi import SpiCapabilities, SpiChannel, SpiDev, SpiExchangeResult

__all__ = [
    "CompletionUnknownError",
    "DeviceError",
    "DeviceIdentity",
    "I2cCapabilities",
    "I2cChannel",
    "I2cMessage",
    "I2cInfo",
    "OpenHidBusError",
    "SMBus",
    "SpiCapabilities",
    "SpiChannel",
    "SpiDev",
    "SpiExchangeResult",
    "TransportError",
    "UnsupportedOperationError",
    "i2c_msg",
]
