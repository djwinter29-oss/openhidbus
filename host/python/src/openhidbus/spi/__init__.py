"""SPI channel abstractions and spidev-style API."""

from .capabilities import SpiCapabilities
from .channel import SpiChannel, SpiExchangeResult
from .info import SpiInfo
from .spidev import SpiDev

__all__ = ["SpiCapabilities", "SpiChannel", "SpiDev", "SpiExchangeResult", "SpiInfo"]
