"""Public package exports use the layered implementations."""

from openhidbus import (
    DeviceIdentity,
    I2cCapabilities,
    I2cChannel,
    I2cClock,
    I2cInfo,
    I2cMessage,
    SMBus,
    SpiClock,
    SpiConfiguration,
    SpiDev,
    SpiExchange,
    SpiInfo,
    SpiTransferResult,
    i2c,
    spi,
)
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
from openhidbus.transport import open_adapter
from openhidbus.transport.hidapi import open_adapter as legacy_open_adapter
from openhidbus.transport.identity import DeviceIdentity as LayeredDeviceIdentity


def test_public_package_exports():
    assert SMBus is LayeredSMBus is i2c.SMBus
    assert I2cCapabilities is i2c.I2cCapabilities
    assert I2cChannel is i2c.I2cChannel
    assert I2cClock is i2c.I2cClock
    assert I2cMessage is i2c.I2cMessage
    assert I2cInfo is LayeredI2cInfo
    assert DeviceIdentity is LayeredDeviceIdentity
    assert SpiDev is LayeredSpiDev is spi.SpiDev
    assert SpiClock is spi.SpiClock
    assert SpiConfiguration is spi.SpiConfiguration
    assert SpiInfo is LayeredSpiInfo is spi.SpiInfo
    assert SpiExchange is LayeredSpiExchange is spi.SpiExchange
    assert SpiTransferResult is LayeredSpiTransferResult is spi.SpiTransferResult
    assert open_adapter is legacy_open_adapter
