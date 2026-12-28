"""SPI channel abstractions and spidev-style API."""

from openhidbus.spi.capabilities import SpiCapabilities
from openhidbus.spi.channel import SpiChannel, SpiExchangeResult
from openhidbus.spi.clock import SpiClock
from openhidbus.spi.config import SpiConfiguration, verify_spidev_settings
from openhidbus.spi.host_channel import (
    HidSpiChannel,
    SpiHidAdapter,
    open_spi_channel,
    read_spi_info,
)
from openhidbus.spi.info import SpiInfo
from openhidbus.spi.spidev import SpiDev
from openhidbus.spi.transfer import SpiExchange, SpiTransferResult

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
