"""Hardware-independent OpenHIDBus Python host foundations."""

from .errors import (
    CompletionUnknownError,
    DeviceError,
    OpenHidBusError,
    SMBusBlockLengthError,
    TransportError,
    UnsupportedOperationError,
)
from .i2c import (
    I2cCapabilities,
    I2cChannel,
    I2cInfo,
    I2cMessage,
    I2cTransferResult,
    SMBus,
    i2c_msg,
)
from .protocol.identity import DeviceIdentity
from .spi import SpiCapabilities, SpiChannel, SpiDev, SpiExchangeResult, SpiInfo

__all__ = [
    "CompletionUnknownError",
    "DeviceError",
    "DeviceIdentity",
    "I2cCapabilities",
    "I2cChannel",
    "I2cMessage",
    "I2cInfo",
    "I2cTransferResult",
    "OpenHidBusError",
    "SMBus",
    "SMBusBlockLengthError",
    "SpiCapabilities",
    "SpiChannel",
    "SpiDev",
    "SpiExchangeResult",
    "SpiInfo",
    "TransportError",
    "UnsupportedOperationError",
    "i2c_msg",
]
