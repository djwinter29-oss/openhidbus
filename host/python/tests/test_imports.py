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
from openhidbus.adapter.device import open_adapter as legacy_open_adapter
from openhidbus.backends.hidapi import Candidate
from openhidbus.codecs import ResponseReassembler, StreamHeader, fragment_message
from openhidbus.i2c import I2cInfo as LayeredI2cInfo
from openhidbus.i2c.hid import open_i2c_channel as legacy_open_i2c_channel
from openhidbus.i2c.host_channel import open_i2c_channel
from openhidbus.i2c.smbus import SMBus as LayeredSMBus
from openhidbus.session import HidSession, open_session
from openhidbus.session.channels import HidChannel
from openhidbus.spi import (
    SpiExchange as LayeredSpiExchange,
)
from openhidbus.spi import (
    SpiInfo as LayeredSpiInfo,
)
from openhidbus.spi import (
    SpiTransferResult as LayeredSpiTransferResult,
)
from openhidbus.spi.hid import open_spi_channel as legacy_open_spi_channel
from openhidbus.spi.host_channel import open_spi_channel
from openhidbus.spi.spidev import SpiDev as LayeredSpiDev
from openhidbus.transport import open_session as legacy_open_session
from openhidbus.transport.backend import Candidate as LegacyCandidate
from openhidbus.transport.channels import HidChannel as LegacyHidChannel
from openhidbus.transport.protocol import DeviceIdentity as LayeredDeviceIdentity
from openhidbus.transport.protocol import (
    ResponseReassembler as LegacyResponseReassembler,
)
from openhidbus.transport.protocol import StreamHeader as LegacyStreamHeader
from openhidbus.transport.protocol import fragment_message as legacy_fragment_message
from openhidbus.transport.session import HidSession as LegacyHidSession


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
    assert open_adapter.__module__ == "openhidbus.adapter.facade"
    assert open_session.__module__ == "openhidbus.session.connection"


def test_legacy_imports_reference_the_canonical_implementations():
    assert legacy_open_adapter is open_adapter
    assert legacy_open_session is open_session
    assert LegacyHidSession is HidSession
    assert LegacyCandidate is Candidate
    assert LegacyHidChannel is HidChannel
    assert legacy_open_i2c_channel is open_i2c_channel
    assert legacy_open_spi_channel is open_spi_channel


def test_legacy_protocol_imports_share_codec_types():
    assert ResponseReassembler is LegacyResponseReassembler
    assert StreamHeader is LegacyStreamHeader
    assert fragment_message is legacy_fragment_message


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
