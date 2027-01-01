# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Public package exports refer to the same API types."""

import ast
import importlib
from pathlib import Path

import pytest

from openhidbus import (
    AdapterHandle,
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
from openhidbus.i2c.smbus import SMBus as LayeredSMBus
from openhidbus.ohbp import AdapterHandle as ProtocolAdapterHandle
from openhidbus.ohbp import (
    i2c_channel,
    i2c_commands,
    spi_channel,
    spi_commands,
)
from openhidbus.ohbp.i2c_info import I2cCapabilities as ProtocolI2cCapabilities
from openhidbus.ohbp.i2c_info import I2cInfo as LayeredI2cInfo
from openhidbus.ohbp.reports import DeviceIdentity as LayeredDeviceIdentity
from openhidbus.ohbp.spi_commands import SpiExchange as LayeredSpiExchange
from openhidbus.ohbp.spi_commands import SpiTransferResult as LayeredSpiTransferResult
from openhidbus.ohbp.spi_info import SpiInfo as LayeredSpiInfo
from openhidbus.spi.spidev import SpiDev as LayeredSpiDev


def test_public_package_exports():
    assert AdapterHandle is ProtocolAdapterHandle
    assert SMBus is LayeredSMBus is i2c.SMBus
    assert I2cCapabilities is ProtocolI2cCapabilities
    assert I2cChannel is i2c_channel.I2cChannel
    assert I2cClock is i2c_commands.I2cClock
    assert I2cClockResult is i2c_channel.I2cClockResult
    assert I2cMessage is i2c.I2cMessage
    assert I2cInfo is LayeredI2cInfo
    assert DeviceIdentity is LayeredDeviceIdentity
    assert SpiDev is LayeredSpiDev is spi.SpiDev
    assert SpiClock is spi_commands.SpiClock
    assert SpiClockResult is spi_channel.SpiClockResult
    assert SpiConfigResult is spi_channel.SpiConfigResult
    assert SpiConfiguration is spi_commands.SpiConfiguration
    assert SpiInfo is LayeredSpiInfo
    assert SpiSettings is spi_channel.SpiSettings
    assert SpiExchange is LayeredSpiExchange
    assert SpiTransferResult is LayeredSpiTransferResult
    assert set(i2c.__all__) == {"SMBus", "I2cMessage", "i2c_msg"}
    assert set(spi.__all__) == {"SpiDev", "verify_spidev_settings"}


def test_hid_transport_facade_exposes_only_its_supported_surface():
    from openhidbus import hid_transport

    assert set(hid_transport.__all__) == {
        "HidApiBindingError",
        "HidApiEnumerationError",
        "HidHandle",
        "HidFilter",
        "HidInterface",
        "open_interface",
        "search_interfaces",
    }
    assert not hasattr(hid_transport, "HidApiBinding")
    assert not hasattr(hid_transport, "HidDevice")


def test_host_modules_use_direct_backend_and_wire_codecs():
    source_root = Path(__file__).parents[1] / "src" / "openhidbus"
    protocol_root = source_root / "ohbp"
    transport_root = source_root / "hid_transport"
    io_owners = {
        source_root / "backend.py",
        source_root / "_hid_io.py",
        source_root / "ohbp" / "_discovery.py",
    }
    violations = []

    for path in source_root.rglob("*.py"):
        if path.is_relative_to(protocol_root) or path.is_relative_to(transport_root):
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
                if (
                    module == "openhidbus.adapter"
                    or module.startswith("openhidbus.adapter.")
                    or (
                        path not in io_owners
                        and (
                            module == "openhidbus.hid_transport"
                            or module.startswith("openhidbus.hid_transport.")
                        )
                    )
                ):
                    violations.append(f"{path.relative_to(source_root)}: {module}")

    assert not violations, "Use direct backend owners and pure wire codecs: " + ", ".join(
        violations
    )


def test_backend_modules_import_hid_transport_through_its_package_facade():
    source_root = Path(__file__).parents[1] / "src" / "openhidbus"
    violations = []

    for path in (
        source_root / "backend.py",
        source_root / "_hid_io.py",
        source_root / "ohbp" / "_discovery.py",
    ):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            else:
                continue
            for module in modules:
                if module.startswith("openhidbus.hid_transport."):
                    violations.append(f"{path.relative_to(source_root)}: {module}")

    assert not violations, "Import HID transport APIs from its package facade: " + ", ".join(
        violations
    )


def test_runtime_package_and_separate_request_tracker_are_removed():
    source_root = Path(__file__).parents[1] / "src" / "openhidbus"
    assert not (source_root / "adapter" / "runtime").exists()
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("openhidbus.adapter.runtime")
    channel_tree = ast.parse((source_root / "_channels.py").read_text(encoding="utf-8"))
    assert not any(
        isinstance(node, ast.ClassDef)
        and node.name == "_RequestTracker"
        or isinstance(node, ast.Attribute)
        and node.attr == "_tracker"
        for node in ast.walk(channel_tree)
    )


def test_adapter_implementation_is_in_ohbp_without_a_separate_package():
    from openhidbus import AdapterStatus, HidAdapter

    source_root = Path(__file__).parents[1] / "src" / "openhidbus"
    assert not (source_root / "adapter").exists()
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("openhidbus.adapter")
    assert HidAdapter.__module__ == "openhidbus.ohbp._adapter"
    assert AdapterStatus.__module__ == "openhidbus.ohbp._adapter"


def test_ohbp_codecs_have_only_pure_dependencies():
    protocol_root = Path(__file__).parents[1] / "src" / "openhidbus" / "ohbp"
    violations = []
    for path in protocol_root.rglob("*.py"):
        if path.name not in (
            "codec.py",
            "descriptor.py",
            "reports.py",
            "i2c_address.py",
            "i2c_info.py",
            "spi_info.py",
            "i2c_commands.py",
            "spi_commands.py",
        ):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level > 1:
                    violations.append(f"{path.relative_to(protocol_root)}: relative parent import")
                modules = [node.module or ""]
            else:
                continue
            for module in modules:
                if (
                    module == "openhidbus"
                    or (
                        module.startswith("openhidbus.")
                        and module != "openhidbus.errors"
                        and module != "openhidbus.ohbp"
                        and not module.startswith("openhidbus.ohbp.")
                    )
                    or module.split(".")[0]
                    in {
                        "threading",
                        "concurrent",
                        "queue",
                        "time",
                        "os",
                        "sys",
                        "importlib",
                    }
                ):
                    violations.append(f"{path.relative_to(protocol_root)}: {module}")
    assert not violations, "OHBP codecs must not depend on execution or I/O: " + ", ".join(
        violations
    )


def test_ohbp_facade_exposes_descriptive_information_not_codec_plumbing():
    from openhidbus import ohbp
    from openhidbus.ohbp._adapter import HidAdapter

    assert set(ohbp.__all__) == {"get_adapter", "AdapterHandle"}
    assert ohbp.AdapterHandle.__module__ == "openhidbus.ohbp.handle"
    assert not hasattr(ohbp, "read_report_declarations")
    assert not hasattr(ohbp, "ResponseReassembler")
    assert not hasattr(ohbp.AdapterHandle, "_submit_reset")
    for name in (
        "get_device_info",
        "get_i2c_info",
        "get_spi_info",
        "device_reset",
        "i2c_read",
        "i2c_write",
        "i2c_write_read",
        "spi_setup",
        "spi_read",
        "spi_write",
        "spi_transfer",
    ):
        assert getattr(HidAdapter, name) is getattr(ohbp.AdapterHandle, name)
        assert name in ohbp.AdapterHandle.__dict__
    for name in (
        "read_adapter_feature",
        "send_i2c_channel",
        "open_i2c_channel",
        "open_spi_channel",
    ):
        assert not hasattr(ohbp.AdapterHandle, name)


def test_ohbp_handle_does_not_import_application_execution():
    source = Path(__file__).parents[1] / "src" / "openhidbus" / "ohbp" / "handle.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules = [node.module or ""]
        else:
            continue
        for module in modules:
            assert not module.startswith("openhidbus.") or (
                module.startswith("openhidbus.ohbp.")
                or module in ("openhidbus.errors", "openhidbus._channels")
            ), module


def test_ohbp_backend_dependencies_are_confined_to_adapter_and_discovery():
    protocol_root = Path(__file__).parents[1] / "src" / "openhidbus" / "ohbp"
    for path in protocol_root.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        allowed = {"openhidbus.errors", "openhidbus._channels"}
        if path.name in ("_adapter.py", "_discovery.py"):
            allowed.update({"openhidbus.backend", "openhidbus._hid_io"})
        if path.name == "_discovery.py":
            allowed.add("openhidbus.hid_transport")
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            else:
                continue
            for module in modules:
                assert not module.startswith("openhidbus.") or (
                    module == "openhidbus.ohbp"
                    or module.startswith("openhidbus.ohbp.")
                    or module in allowed
                ), f"{path.name}: {module}"


def test_wrapper_packages_do_not_parse_ohbp_reports():
    source_root = Path(__file__).parents[1] / "src" / "openhidbus"
    for package in ("i2c", "spi"):
        for path in (source_root / package).glob("*.py"):
            assert path.name not in ("commands.py", "info.py", "host_channel.py", "channel.py")
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Attribute):
                    assert node.attr not in ("from_report", "parse_response"), str(path)
                if isinstance(node, ast.ImportFrom):
                    assert node.module not in (
                        "openhidbus.ohbp.codec",
                        "openhidbus.ohbp.descriptor",
                        "openhidbus._channels",
                    ), str(path)


def test_hid_transport_modules_do_not_import_the_parent_package():
    transport_root = Path(__file__).parents[1] / "src" / "openhidbus" / "hid_transport"
    violations = []

    for path in transport_root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level > 1:
                    violations.append(f"{path.relative_to(transport_root)}: relative parent import")
                modules = [node.module or ""]
            else:
                continue
            for module in modules:
                if module.startswith("openhidbus.") and not module.startswith(
                    "openhidbus.hid_transport."
                ):
                    violations.append(f"{path.relative_to(transport_root)}: {module}")

    assert not violations, "HID transport must not import its parent package: " + ", ".join(
        violations
    )
