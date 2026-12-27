"""Public package exports use the layered implementations."""

from openhidbus import DeviceIdentity, I2cCapabilities, I2cChannel, I2cInfo, I2cMessage, SMBus, SpiDev
from openhidbus import i2c, spi
from openhidbus.i2c.smbus import SMBus as LayeredSMBus
from openhidbus.i2c import I2cInfo as LayeredI2cInfo
from openhidbus.protocol.identity import DeviceIdentity as LayeredDeviceIdentity
from openhidbus.spi.spidev import SpiDev as LayeredSpiDev


def test_public_package_exports():
    assert SMBus is LayeredSMBus is i2c.SMBus
    assert I2cCapabilities is i2c.I2cCapabilities
    assert I2cChannel is i2c.I2cChannel
    assert I2cMessage is i2c.I2cMessage
    assert I2cInfo is LayeredI2cInfo
    assert DeviceIdentity is LayeredDeviceIdentity
    assert SpiDev is LayeredSpiDev is spi.SpiDev
