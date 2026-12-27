"""Hardware-independent OpenHIDBus Python host foundations."""

from .errors import (
    CompletionUnknownError,
    DeviceError,
    OpenHidBusError,
    SMBusBlockLengthError,
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
)
from .i2c import (
    I2cCapabilities,
    I2cChannel,
    I2cClock,
    I2cInfo,
    I2cMessage,
    I2cTransferResult,
    SMBus,
    i2c_msg,
)
from .protocol.identity import DeviceIdentity
from .spi import (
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
from .transport.simulator import SimulatorAdapter, open_simulator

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
    "SimulatorAdapter",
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
    "open_simulator",
]
