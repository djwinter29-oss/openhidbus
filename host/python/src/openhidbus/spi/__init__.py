# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""SPI channel abstractions and spidev-style API."""

from openhidbus.spi.channel import (
    SpiChannel,
    SpiClockResult,
    SpiConfigResult,
    SpiExchangeResult,
    SpiExternalSelectCoordinator,
    SpiSelectEvent,
    SpiSelectOutcome,
    SpiSelectSelection,
    SpiSettings,
)
from openhidbus.spi.commands import (
    SpiClock,
    SpiConfiguration,
    SpiExchange,
    SpiTransferResult,
)
from openhidbus.spi.host_channel import (
    HidSpiChannel,
    SpiHidAdapter,
    open_spi_channel,
    read_spi_info,
)
from openhidbus.spi.info import SpiCapabilities, SpiInfo
from openhidbus.spi.spidev import SpiDev, verify_spidev_settings

__all__ = [
    "SpiCapabilities",
    "SpiChannel",
    "SpiClock",
    "SpiClockResult",
    "SpiConfigResult",
    "SpiConfiguration",
    "SpiDev",
    "HidSpiChannel",
    "SpiHidAdapter",
    "SpiExchange",
    "SpiExchangeResult",
    "SpiExternalSelectCoordinator",
    "SpiSelectOutcome",
    "SpiSelectEvent",
    "SpiSelectSelection",
    "SpiInfo",
    "SpiSettings",
    "SpiTransferResult",
    "open_spi_channel",
    "read_spi_info",
    "verify_spidev_settings",
]
