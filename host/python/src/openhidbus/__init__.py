# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Hardware-independent OpenHIDBus Python host foundations."""

from importlib.metadata import PackageNotFoundError, version

from openhidbus._channels import ChannelResetAuthorization, ChannelResetResult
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
from openhidbus.ohbp import AdapterHandle, get_adapter
from openhidbus.ohbp._adapter import (
    AdapterStatus,
    HidAdapter,
    discover_adapters,
    open_adapter,
)
from openhidbus.ohbp.i2c_address import I2cAddress
from openhidbus.ohbp.i2c_channel import I2cChannel, I2cClockResult
from openhidbus.ohbp.i2c_commands import I2cClock, I2cTransferResult
from openhidbus.ohbp.i2c_info import I2cCapabilities, I2cInfo
from openhidbus.ohbp.reports import DeviceIdentity, SystemStatus
from openhidbus.ohbp.reset import (
    SystemResetAuthorization,
    SystemResetOutcome,
    SystemResetRecoveryTimeout,
)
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
from openhidbus.ohbp.spi_commands import SpiClock, SpiConfiguration, SpiExchange, SpiTransferResult
from openhidbus.ohbp.spi_info import SpiCapabilities, SpiInfo
from openhidbus.spi import SpiDev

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
    "get_adapter",
    "i2c_msg",
    "open_adapter",
]
