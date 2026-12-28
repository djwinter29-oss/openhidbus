"""Public package exports use the layered implementations."""

import ast
from pathlib import Path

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
from openhidbus.adapter import open_adapter
from openhidbus.codecs import ResponseReassembler, StreamHeader, fragment_message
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
from openhidbus.transport import open_session
from openhidbus.transport.protocol import DeviceIdentity as LayeredDeviceIdentity
from openhidbus.transport.protocol import (
    ResponseReassembler as LegacyResponseReassembler,
)
from openhidbus.transport.protocol import StreamHeader as LegacyStreamHeader
from openhidbus.transport.protocol import fragment_message as legacy_fragment_message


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
    assert open_adapter.__module__ == "openhidbus.adapter.device"
    assert open_session.__module__ == "openhidbus.transport.session"


def test_legacy_protocol_imports_share_codec_types():
    assert ResponseReassembler is LegacyResponseReassembler
    assert StreamHeader is LegacyStreamHeader
    assert fragment_message is legacy_fragment_message


def test_transport_does_not_import_bus_or_cli_layers():
    transport = Path(__file__).parents[1] / "src" / "openhidbus" / "transport"
    blocked = {"i2c", "spi", "cli"}
    for path in transport.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            else:
                continue
            assert not any(
                blocked.intersection(name.split(".")) for name in names
            ), path


def test_package_source_uses_absolute_imports():
    package = Path(__file__).parents[1] / "src" / "openhidbus"
    for path in package.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        relative = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.level
        ]
        assert not relative, path


def test_cli_does_not_import_transport():
    cli = Path(__file__).parents[1] / "src" / "openhidbus" / "cli"
    for path in cli.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert "transport" not in node.module.split("."), path
            elif isinstance(node, ast.Import):
                assert all(
                    "transport" not in alias.name.split(".") for alias in node.names
                ), path
