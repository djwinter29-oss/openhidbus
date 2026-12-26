"""SPI channel abstractions and spidev-style API."""

from .capabilities import SpiCapabilities
from .channel import SpiChannel, SpiExchangeResult
from .device import SpiDev

__all__ = ["SpiCapabilities", "SpiChannel", "SpiDev", "SpiExchangeResult"]
