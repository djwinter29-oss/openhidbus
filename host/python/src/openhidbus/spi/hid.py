"""Compatibility imports for the SPI host channel."""

from openhidbus.spi.host_channel import (
    HidSpiChannel,
    SpiHidAdapter,
    open_spi_channel,
    read_spi_info,
)

__all__ = ["HidSpiChannel", "SpiHidAdapter", "open_spi_channel", "read_spi_info"]
