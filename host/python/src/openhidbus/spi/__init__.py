"""SPI channel abstractions and spidev-style API."""

from .capabilities import SpiCapabilities
from .channel import SpiChannel, SpiExchangeResult
from .clock import SpiClock
from .config import SpiConfiguration, verify_spidev_settings
from .hid import (
    HidSpiChannel,
    SpiHidAdapter,
    open_spi_channel,
    read_spi_info,
)
from .info import SpiInfo
from .spidev import SpiDev
from .transfer import SpiExchange, SpiTransferResult

__all__ = [
    "SpiCapabilities",
    "SpiChannel",
    "SpiClock",
    "SpiConfiguration",
    "SpiDev",
    "HidSpiChannel",
    "SpiHidAdapter",
    "SpiExchange",
    "SpiExchangeResult",
    "SpiInfo",
    "SpiTransferResult",
    "open_spi_channel",
    "read_spi_info",
    "verify_spidev_settings",
]
