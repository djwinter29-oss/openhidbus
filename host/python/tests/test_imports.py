# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Public package exports refer to the same API types."""

from openhidbus import (
    DeviceIdentity,
    I2cCapabilities,
    I2cChannel,
    I2cClock,
    I2cClockResult,
    I2cInfo,
    I2cMessage,
    SMBus,
    SpiClock,
    SpiClockResult,
    SpiConfigResult,
    SpiConfiguration,
    SpiDev,
    SpiExchange,
    SpiInfo,
    SpiSettings,
    SpiTransferResult,
    i2c,
    spi,
)
from openhidbus.codecs import DeviceIdentity as LayeredDeviceIdentity
from openhidbus.i2c import I2cInfo as LayeredI2cInfo
from openhidbus.i2c.smbus import SMBus as LayeredSMBus
from openhidbus.spi import (
    SpiExchange as LayeredSpiExchange,
)
from openhidbus.spi import (
    SpiInfo as LayeredSpiInfo,
)
from openhidbus.spi import (
    SpiTransferResult as LayeredSpiTransferResult,
)
from openhidbus.spi.spidev import SpiDev as LayeredSpiDev


def test_public_package_exports():
    assert SMBus is LayeredSMBus is i2c.SMBus
    assert I2cCapabilities is i2c.I2cCapabilities
    assert I2cChannel is i2c.I2cChannel
    assert I2cClock is i2c.I2cClock
    assert I2cClockResult is i2c.I2cClockResult
    assert I2cMessage is i2c.I2cMessage
    assert I2cInfo is LayeredI2cInfo
    assert DeviceIdentity is LayeredDeviceIdentity
    assert SpiDev is LayeredSpiDev is spi.SpiDev
    assert SpiClock is spi.SpiClock
    assert SpiClockResult is spi.SpiClockResult
    assert SpiConfigResult is spi.SpiConfigResult
    assert SpiConfiguration is spi.SpiConfiguration
    assert SpiInfo is LayeredSpiInfo is spi.SpiInfo
    assert SpiSettings is spi.SpiSettings
    assert SpiExchange is LayeredSpiExchange is spi.SpiExchange
    assert SpiTransferResult is LayeredSpiTransferResult is spi.SpiTransferResult
