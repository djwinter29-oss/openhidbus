"""Public package exports use the layered implementations."""

import ast
from pathlib import Path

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
from openhidbus.adapter import open_adapter
from openhidbus.codecs import DeviceIdentity as LayeredDeviceIdentity
from openhidbus.i2c import I2cInfo as LayeredI2cInfo
from openhidbus.i2c.smbus import SMBus as LayeredSMBus
from openhidbus.session import open_session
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
    assert open_adapter.__module__ == "openhidbus.adapter.facade"
    assert open_session.__module__ == "openhidbus.session.connection"


def test_session_and_backends_do_not_import_bus_or_cli_layers():
    package = Path(__file__).parents[1] / "src" / "openhidbus"
    blocked = {"i2c", "spi", "cli"}
    paths = (
        path for layer in ("session", "backends")
        for path in (package / layer).glob("*.py")
    )
    for path in paths:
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


def test_bus_codecs_do_not_import_host_io_layers():
    package = Path(__file__).parents[1] / "src" / "openhidbus"
    blocked = {"adapter", "backends", "cli", "host_channel", "session"}
    for bus in ("i2c", "spi"):
        for module in ("commands.py", "info.py"):
            path = package / bus / module
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module]
                else:
                    continue
                assert not any(blocked.intersection(name.split(".")) for name in names), path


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


def test_cli_does_not_import_session_or_backends():
    cli = Path(__file__).parents[1] / "src" / "openhidbus" / "cli"
    blocked = {"transport", "session", "backends"}
    for path in cli.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not blocked.intersection(node.module.split(".")), path
            elif isinstance(node, ast.Import):
                assert all(
                    not blocked.intersection(alias.name.split(".")) for alias in node.names
                ), path
