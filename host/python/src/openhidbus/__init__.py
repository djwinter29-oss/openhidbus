"""Hardware-independent OpenHIDBus Python host foundations."""

from openhidbus.errors import (
    CompletionUnknownError,
    DeviceError,
    OpenHidBusError,
    SessionMismatchError,
    SMBusBlockLengthError,
    TransportError,
    UnsupportedOperationError,
)
from openhidbus.i2c import (
    I2cCapabilities,
    I2cChannel,
    I2cClock,
    I2cInfo,
    I2cMessage,
    I2cTransferResult,
    SMBus,
    i2c_msg,
)
from openhidbus.spi import (
    SpiCapabilities,
    SpiChannel,
    SpiClock,
    SpiConfiguration,
    SpiDev,
    SpiExchange,
    SpiExchangeResult,
    SpiInfo,
    SpiTransferResult,
)
from openhidbus.transport.protocol import DeviceIdentity

__all__ = [
    "CompletionUnknownError",
    "DeviceError",
    "DeviceIdentity",
    "I2cCapabilities",
    "I2cChannel",
    "I2cClock",
    "I2cMessage",
    "I2cInfo",
    "I2cTransferResult",
    "OpenHidBusError",
    "SMBus",
    "SMBusBlockLengthError",
    "SessionMismatchError",
    "SpiCapabilities",
    "SpiChannel",
    "SpiClock",
    "SpiConfiguration",
    "SpiDev",
    "SpiExchange",
    "SpiExchangeResult",
    "SpiInfo",
    "SpiTransferResult",
    "TransportError",
    "UnsupportedOperationError",
    "i2c_msg",
]
