# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Public package exports refer to the same API types."""

import ast
import importlib
from pathlib import Path

import pytest

from openhidbus import (
    Adapter,
    DeviceIdentity,
    I2cCapabilities,
    I2cChannel,
    I2cClockResult,
    I2cInfo,
    I2cMessage,
    SMBus,
    SpiClockResult,
    SpiConfigResult,
    SpiDev,
    SpiInfo,
    SpiSettings,
    SpiTransferResult,
    i2c,
    spi,
)
from openhidbus.i2c.smbus import SMBus as LayeredSMBus
from openhidbus.ohbp import Adapter as ProtocolAdapter
from openhidbus.ohbp import (
    i2c_channel,
    spi_channel,
)
from openhidbus.ohbp._adapter import DeviceIdentity as LayeredDeviceIdentity
from openhidbus.ohbp._stream import SpiTransferResult as LayeredSpiTransferResult
from openhidbus.ohbp.i2c_info import I2cCapabilities as ProtocolI2cCapabilities
from openhidbus.ohbp.i2c_info import I2cInfo as LayeredI2cInfo
from openhidbus.ohbp.spi_info import SpiInfo as LayeredSpiInfo
from openhidbus.spi.spidev import SpiDev as LayeredSpiDev


def test_public_package_exports():
    assert Adapter is ProtocolAdapter
    assert SMBus is LayeredSMBus is i2c.SMBus
    assert I2cCapabilities is ProtocolI2cCapabilities
    assert I2cChannel is i2c_channel.I2cChannel
    assert I2cClockResult is i2c_channel.I2cClockResult
    assert I2cMessage is i2c.I2cMessage
    assert I2cInfo is LayeredI2cInfo
    assert DeviceIdentity is LayeredDeviceIdentity
    assert SpiDev is LayeredSpiDev is spi.SpiDev
    assert SpiClockResult is spi_channel.SpiClockResult
    assert SpiConfigResult is spi_channel.SpiConfigResult
    assert SpiInfo is LayeredSpiInfo
    assert SpiSettings is spi_channel.SpiSettings
    assert SpiTransferResult is LayeredSpiTransferResult
    assert set(i2c.__all__) == {"SMBus", "I2cMessage", "i2c_msg"}
    assert set(spi.__all__) == {"SpiDev", "verify_spidev_settings"}


def test_wire_codecs_are_private_and_have_no_legacy_modules():
    import openhidbus
    from openhidbus import ohbp

    for name in ("I2cClock", "SpiClock", "SpiConfiguration", "SpiExchange"):
        assert not hasattr(openhidbus, name)
        assert not hasattr(ohbp, name)
    for name in ("codec", "i2c_commands", "spi_commands"):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(f"openhidbus.ohbp.{name}")
    frame = importlib.import_module("openhidbus.ohbp._frame")
    assert not hasattr(frame, "StreamHeader")
    assert not hasattr(frame, "I2cTransfer")
    stream = importlib.import_module("openhidbus.ohbp._stream")
    assert not hasattr(stream, "fragment_message")
    assert not hasattr(stream, "ResponseReassembler")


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


def test_application_modules_use_ohbp_instead_of_hid_transport():
    source_root = Path(__file__).parents[1] / "src" / "openhidbus"
    protocol_root = source_root / "ohbp"
    transport_root = source_root / "hid_transport"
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
                    or module == "openhidbus.hid_transport"
                    or module.startswith("openhidbus.hid_transport.")
                ):
                    violations.append(f"{path.relative_to(source_root)}: {module}")

    assert not violations, "Use the public OHBP API: " + ", ".join(violations)


@pytest.mark.parametrize("name", ["backend", "_channels", "_hid_io"])
def test_top_level_plumbing_modules_are_removed(name):
    source_root = Path(__file__).parents[1] / "src" / "openhidbus"
    assert not (source_root / f"{name}.py").exists()
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(f"openhidbus.{name}")


def test_ohbp_transport_imports_hid_transport_through_its_package_facade():
    source_root = Path(__file__).parents[1] / "src" / "openhidbus"
    violations = []

    for path in (
        source_root / "ohbp" / "_transport.py",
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
    channel_tree = ast.parse((source_root / "ohbp" / "_transport.py").read_text(encoding="utf-8"))
    assert not any(
        isinstance(node, ast.ClassDef)
        and node.name == "_RequestTracker"
        or isinstance(node, ast.Attribute)
        and node.attr == "_tracker"
        for node in ast.walk(channel_tree)
    )


def test_adapter_implementation_is_in_ohbp_without_a_separate_package():
    from openhidbus import Adapter, AdapterStatus

    source_root = Path(__file__).parents[1] / "src" / "openhidbus"
    assert not (source_root / "adapter").exists()
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("openhidbus.adapter")
    assert Adapter.__module__ == "openhidbus.ohbp.handle"
    assert AdapterStatus.__module__ == "openhidbus.ohbp.handle"


def test_adapter_has_no_recovery_framework_or_implicit_sharing():
    from openhidbus import ohbp
    from openhidbus.ohbp import handle

    assert not hasattr(ohbp.Adapter, "wait_for_device_reset")
    for name in (
        "_ResetRecovery",
        "_SharedAdapter",
        "_shared",
        "_facade_adapter",
        "_release_facade_adapter",
        "get_adapter",
        "open_adapter",
    ):
        assert not hasattr(handle, name)


def test_ohbp_codecs_have_only_pure_dependencies():
    protocol_root = Path(__file__).parents[1] / "src" / "openhidbus" / "ohbp"
    violations = []
    for path in protocol_root.rglob("*.py"):
        if path.name not in (
            "_frame.py",
            "_stream.py",
            "descriptor.py",
            "_adapter.py",
            "i2c_address.py",
            "i2c_info.py",
            "spi_info.py",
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
    from openhidbus.ohbp.handle import Adapter

    assert {"get_adapter", "open_adapter", "discover_adapters", "Adapter"} <= set(ohbp.__all__)
    assert all(getattr(ohbp, name) is not None for name in ohbp.__all__)
    assert ohbp.DeviceIdentity is DeviceIdentity
    assert ohbp.I2cCapabilities is I2cCapabilities
    assert ohbp.SpiSettings is SpiSettings
    with pytest.raises(AttributeError):
        _ = ohbp.unknown_public_api
    assert ohbp.Adapter.__module__ == "openhidbus.ohbp.handle"
    assert not hasattr(ohbp, "read_report_declarations")
    assert not hasattr(ohbp, "ResponseReassembler")
    assert not hasattr(ohbp.Adapter, "_submit_reset")
    for name in (
        "get_device_info",
        "get_i2c_info",
        "get_spi_info",
        "device_reset",
        "i2c_read",
        "i2c_write",
        "i2c_write_read",
        "i2c_setup",
        "i2c_invalidate",
        "spi_setup",
        "spi_read",
        "spi_write",
        "spi_transfer",
        "spi_invalidate",
    ):
        assert getattr(Adapter, name) is getattr(ohbp.Adapter, name)
        assert name in ohbp.Adapter.__dict__
    for name in (
        "read_adapter_feature",
        "send_i2c_channel",
        "open_i2c_channel",
        "open_spi_channel",
        "feature_report",
        "diagnostic_feature_report",
        "_send_i2c_channel",
        "_send_spi_channel",
        "_send_channel",
        "_exchange_stream",
    ):
        assert not hasattr(ohbp.Adapter, name)


def test_consumers_use_only_the_public_ohbp_api():
    source_root = Path(__file__).parents[1] / "src" / "openhidbus"
    violations = []
    for path in source_root.rglob("*.py"):
        relative = path.relative_to(source_root)
        if relative.parts[0] in {"ohbp", "hid_transport"}:
            continue
        package = ".".join(("openhidbus", *relative.parts[:-1]))
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [
                    importlib.util.resolve_name("." * node.level + (node.module or ""), package)
                ]
                if modules[0] == "openhidbus.ohbp":
                    from openhidbus import ohbp

                    for alias in node.names:
                        if alias.name not in ohbp.__all__:
                            violations.append(f"{relative}:{node.lineno}: {alias.name}")
            else:
                modules = []
            for module in modules:
                if module.startswith("openhidbus.ohbp."):
                    violations.append(f"{relative}:{node.lineno}: {module}")
            if isinstance(node, ast.Attribute) and (
                node.attr
                in {
                    "_i2c_channel",
                    "_spi_channel",
                    "_transport",
                    "_i2c_engines",
                    "_spi_engines",
                    "_i2c_engine_locks",
                    "_spi_engine_locks",
                }
                or node.attr.startswith("_")
                and not node.attr.startswith("__")
                and (
                    isinstance(node.value, ast.Name)
                    and node.value.id == "adapter"
                    or isinstance(node.value, ast.Attribute)
                    and node.value.attr in {"adapter", "_handle"}
                )
            ):
                violations.append(f"{relative}:{node.lineno}: {node.attr}")
    assert not violations, "Use the OHBP public facade: " + ", ".join(violations)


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
                module.startswith("openhidbus.ohbp.") or module == "openhidbus.errors"
            ), module


def test_ohbp_hid_dependencies_are_confined_to_transport_and_discovery():
    protocol_root = Path(__file__).parents[1] / "src" / "openhidbus" / "ohbp"
    for path in protocol_root.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        allowed = {"openhidbus.errors"}
        if path.name in ("_discovery.py", "_transport.py"):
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
                        "openhidbus.ohbp._frame",
                        "openhidbus.ohbp._stream",
                        "openhidbus.ohbp.descriptor",
                        "openhidbus.ohbp._transport",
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
