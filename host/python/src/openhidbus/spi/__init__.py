"""SPI channel abstractions and spidev-style API."""

from .capabilities import SpiCapabilities
from .channel import SpiChannel, SpiExchangeResult
from .clock import SpiClock
from .config import SpiConfiguration, verify_spidev_settings
from .info import SpiInfo
from .spidev import SpiDev
from .transfer import SpiExchange, SpiTransferResult

__all__ = [
    "SpiCapabilities",
    "SpiChannel",
    "SpiClock",
    "SpiConfiguration",
    "SpiDev",
    "SpiExchange",
    "SpiExchangeResult",
    "SpiInfo",
    "SpiTransferResult",
    "verify_spidev_settings",
]
