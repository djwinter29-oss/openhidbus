# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Public package exports refer to the same API types."""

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


def test_hidapi_facade_exposes_only_its_supported_surface():
    from openhidbus.backends import hidapi

    assert set(hidapi.__all__) == {
        "HidApiBinding",
        "HidApiBindingError",
        "HidApiEnumerationError",
        "HidDevice",
        "HidHandle",
        "HidFilter",
        "HidInterface",
        "open_interface",
        "search_interfaces",
    }


def test_host_modules_import_only_the_backend_package_api():
    source_root = Path(__file__).parents[1] / "src" / "openhidbus"
    backend_root = source_root / "backends"
    violations = []

    for path in source_root.rglob("*.py"):
        if path.is_relative_to(backend_root):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            else:
                continue
            for module in modules:
                if module.startswith("openhidbus.backends."):
                    violations.append(f"{path.relative_to(source_root)}: {module}")

    assert not violations, "Import backend APIs from openhidbus.backends only: " + ", ".join(
        violations
    )


def test_backend_modules_import_hidapi_through_its_package_facade():
    backend_root = Path(__file__).parents[1] / "src" / "openhidbus" / "backends"
    hidapi_root = backend_root / "hidapi"
    violations = []

    for path in backend_root.rglob("*.py"):
        if path.is_relative_to(hidapi_root):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            else:
                continue
            for module in modules:
                if module.startswith("openhidbus.backends.hidapi."):
                    violations.append(f"{path.relative_to(backend_root)}: {module}")

    assert not violations, "Import HIDAPI APIs from its package facade: " + ", ".join(violations)


def test_hidapi_modules_do_not_import_the_parent_package():
    backend_root = Path(__file__).parents[1] / "src" / "openhidbus" / "backends"
    hidapi_root = backend_root / "hidapi"
    violations = []

    for path in hidapi_root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level > 1:
                    violations.append(f"{path.relative_to(backend_root)}: relative parent import")
                modules = [node.module or ""]
            else:
                continue
            for module in modules:
                if module.startswith("openhidbus.") and not module.startswith(
                    "openhidbus.backends.hidapi."
                ):
                    violations.append(f"{path.relative_to(backend_root)}: {module}")

    assert not violations, "HIDAPI adapter must not import its parent package: " + ", ".join(
        violations
    )
