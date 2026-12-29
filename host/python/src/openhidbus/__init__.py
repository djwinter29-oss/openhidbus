# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Hardware-independent OpenHIDBus Python host foundations."""

from openhidbus.codecs import DeviceIdentity, SystemStatus
from openhidbus.errors import (
    CompletionUnknownError,
    DeviceError,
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
from openhidbus.session.reset import (
    ChannelResetAuthorization,
    ChannelResetResult,
    SystemResetAuthorization,
    SystemResetOutcome,
)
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
    SpiInfo,
    SpiSettings,
    SpiTransferResult,
)

__all__ = [
    "CompletionUnknownError",
    "ChannelResetAuthorization",
    "ChannelResetResult",
    "DeviceError",
    "DeviceIdentity",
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
    "SpiInfo",
    "SpiSettings",
    "SpiTransferResult",
    "SystemStatus",
    "SystemResetAuthorization",
    "SystemResetOutcome",
    "TransportError",
    "UnsupportedOperationError",
    "i2c_msg",
]
