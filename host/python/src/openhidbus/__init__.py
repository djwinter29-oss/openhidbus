# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Hardware-independent OpenHIDBus Python host foundations."""

from importlib.metadata import PackageNotFoundError, version

from openhidbus.errors import (
    CompletionUnknownError,
    DeviceError,
    HidDiscoveryTimeout,
    NotFoundError,
    OpenHidBusError,
    SessionMismatchError,
    SMBusBlockLengthError,
    TransportError,
    UnsupportedOperationError,
)
from openhidbus.i2c import I2cMessage, SMBus, i2c_msg
from openhidbus.ohbp import (
    Adapter,
    AdapterStatus,
    ChannelResetAuthorization,
    ChannelResetResult,
    DeviceIdentity,
    I2cAddress,
    I2cCapabilities,
    I2cChannel,
    I2cClockResult,
    I2cInfo,
    I2cTransferResult,
    SpiCapabilities,
    SpiChannel,
    SpiClockResult,
    SpiConfigResult,
    SpiExchangeResult,
    SpiExternalSelectCoordinator,
    SpiInfo,
    SpiSelectEvent,
    SpiSelectOutcome,
    SpiSelectSelection,
    SpiSettings,
    SpiTransferResult,
    SystemResetAuthorization,
    SystemResetOutcome,
    SystemStatus,
    discover_adapters,
    get_adapter,
    open_adapter,
)
from openhidbus.spi import SpiDev

try:
    __version__ = version("openhidbus")
except PackageNotFoundError:
    __version__ = "0.0.0.dev0"

__all__ = [
    "__version__",
    "AdapterStatus",
    "Adapter",
    "CompletionUnknownError",
    "ChannelResetAuthorization",
    "ChannelResetResult",
    "DeviceError",
    "NotFoundError",
    "DeviceIdentity",
    "HidDiscoveryTimeout",
    "I2cAddress",
    "I2cCapabilities",
    "I2cChannel",
    "I2cClockResult",
    "I2cMessage",
    "I2cInfo",
    "I2cTransferResult",
    "OpenHidBusError",
    "SMBus",
    "SMBusBlockLengthError",
    "SessionMismatchError",
    "SpiCapabilities",
    "SpiChannel",
    "SpiClockResult",
    "SpiConfigResult",
    "SpiDev",
    "SpiExchangeResult",
    "SpiExternalSelectCoordinator",
    "SpiInfo",
    "SpiSettings",
    "SpiSelectOutcome",
    "SpiSelectEvent",
    "SpiSelectSelection",
    "SpiTransferResult",
    "SystemStatus",
    "SystemResetAuthorization",
    "SystemResetOutcome",
    "TransportError",
    "UnsupportedOperationError",
    "discover_adapters",
    "get_adapter",
    "i2c_msg",
    "open_adapter",
]
