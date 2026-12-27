"""SPI channel abstractions and spidev-style API."""

from .capabilities import SpiCapabilities
from .channel import SpiChannel, SpiExchangeResult
from .info import SpiInfo
from .spidev import SpiDev
from .transfer import SpiExchange, SpiTransferResult

__all__ = [
    "SpiCapabilities",
    "SpiChannel",
    "SpiDev",
    "SpiExchange",
    "SpiExchangeResult",
    "SpiInfo",
    "SpiTransferResult",
]
