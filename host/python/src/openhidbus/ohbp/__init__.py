# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
"""Acquire and reuse hardware adapters with decoded information and operations."""

from openhidbus._channels import DEFAULT_TOTAL_WAIT_ALLOWANCE_MS as _DEFAULT_WAIT_MS
from openhidbus._channels import ChannelResetAuthorization, ChannelResetResult
from openhidbus.ohbp.handle import Adapter, AdapterStatus
from openhidbus.ohbp.i2c_address import I2cAddress
from openhidbus.ohbp.i2c_channel import I2cChannel, I2cClockResult
from openhidbus.ohbp.i2c_commands import I2cClock, I2cTransferResult
from openhidbus.ohbp.i2c_info import I2cCapabilities, I2cInfo
from openhidbus.ohbp.reports import DeviceIdentity, SystemStatus
from openhidbus.ohbp.reset import SystemResetAuthorization, SystemResetOutcome
from openhidbus.ohbp.spi_channel import (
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
from openhidbus.ohbp.spi_commands import (
    SpiClock,
    SpiConfiguration,
    SpiExchange,
    SpiTransferResult,
)
from openhidbus.ohbp.spi_info import SpiCapabilities, SpiInfo

__all__ = [
    "Adapter",
    "AdapterStatus",
    "ChannelResetAuthorization",
    "ChannelResetResult",
    "DeviceIdentity",
    "I2cAddress",
    "I2cCapabilities",
    "I2cChannel",
    "I2cClock",
    "I2cClockResult",
    "I2cInfo",
    "I2cTransferResult",
    "SpiCapabilities",
    "SpiChannel",
    "SpiClock",
    "SpiClockResult",
    "SpiConfigResult",
    "SpiConfiguration",
    "SpiExchange",
    "SpiExchangeResult",
    "SpiExternalSelectCoordinator",
    "SpiInfo",
    "SpiSelectEvent",
    "SpiSelectOutcome",
    "SpiSelectSelection",
    "SpiSettings",
    "SpiTransferResult",
    "SystemResetAuthorization",
    "SystemResetOutcome",
    "SystemStatus",
    "discover_adapters",
    "get_adapter",
    "open_adapter",
]


def discover_adapters() -> tuple[str, ...]:
    """List matching hardware selectors without opening devices."""
    from openhidbus.ohbp._discovery import discover_selectors

    return discover_selectors()


def open_adapter(
    selector: str | None = None,
    *,
    bus_io: bool = False,
    total_wait_allowance_ms: int = _DEFAULT_WAIT_MS,
) -> Adapter:
    """Reuse or open the only candidate or an exact selector."""
    from openhidbus.ohbp._discovery import open_adapter as acquire

    return acquire(selector, bus_io=bus_io, total_wait_allowance_ms=total_wait_allowance_ms)


def get_adapter(selector: str | None = None) -> Adapter | None:
    """Reuse the selected adapter, opening it on first use; absence returns None.

    Default acquisition retains its first selected adapter until it closes.
    Enumeration order is not stable. Use an exact selector when choice matters.
    Opening, validation and timeout failures raise; a failed candidate is not skipped.
    """
    from openhidbus.ohbp._discovery import get_adapter as acquire

    return acquire(selector)
