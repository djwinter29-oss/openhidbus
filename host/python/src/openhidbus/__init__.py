# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Hardware-independent OpenHIDBus Python host foundations."""

from importlib.metadata import PackageNotFoundError, version

from openhidbus.adapter.facade import (
    AdapterStatus,
    HidAdapter,
    discover_adapters,
    open_adapter,
)
from openhidbus.adapter.runtime import (
    ChannelResetAuthorization,
    ChannelResetResult,
    HidDiscoveryTimeout,
    SystemResetAuthorization,
    SystemResetOutcome,
    SystemResetRecoveryTimeout,
)
from openhidbus.errors import (
    CompletionUnknownError,
    DeviceError,
    NotFoundError,
    OpenHidBusError,
    SessionMismatchError,
    SMBusBlockLengthError,
    TransportError,
    UnsupportedOperationError,
)
from openhidbus.i2c import (
    I2cAddress,
    I2cCapabilities,
    I2cChannel,
    I2cClock,
    I2cClockResult,
    I2cInfo,
    I2cMessage,
    I2cTransferResult,
    SMBus,
    i2c_msg,
)
from openhidbus.ohbp import AdapterHandle
from openhidbus.adapter.reports import DeviceIdentity, SystemStatus
from openhidbus.spi import (
    SpiCapabilities,
    SpiChannel,
    SpiClock,
    SpiClockResult,
    SpiConfigResult,
    SpiConfiguration,
    SpiDev,
    SpiExchange,
    SpiExchangeResult,
    SpiExternalSelectCoordinator,
    SpiInfo,
    SpiSelectEvent,
    SpiSelectOutcome,
    SpiSelectSelection,
    SpiSettings,
    SpiTransferResult,
)

try:
    __version__ = version("openhidbus")
except PackageNotFoundError:
    __version__ = "0.0.0.dev0"

__all__ = [
    "__version__",
    "AdapterStatus",
    "AdapterHandle",
    "CompletionUnknownError",
    "ChannelResetAuthorization",
    "ChannelResetResult",
    "DeviceError",
    "NotFoundError",
    "DeviceIdentity",
    "HidAdapter",
    "HidDiscoveryTimeout",
    "I2cAddress",
    "I2cCapabilities",
    "I2cChannel",
    "I2cClock",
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
    "SpiClock",
    "SpiClockResult",
    "SpiConfigResult",
    "SpiConfiguration",
    "SpiDev",
    "SpiExchange",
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
    "SystemResetRecoveryTimeout",
    "TransportError",
    "UnsupportedOperationError",
    "discover_adapters",
    "i2c_msg",
    "open_adapter",
]
