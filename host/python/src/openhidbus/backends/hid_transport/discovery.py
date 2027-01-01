# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
"""Generic HID interface enumeration, filtering, and opening."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from openhidbus.backends.hid_transport.errors import HidApiEnumerationError
from openhidbus.backends.hid_transport.filters import HidFilter
from openhidbus.backends.hid_transport.transport import (
    HidHandle,
    _create_binding_device,
    _enumerate_devices,
    _HidApiBinding,
    _HidDevice,
    _load_binding,
    _open_device,
)


@dataclass(frozen=True)
class HidInterface:
    """Platform-neutral metadata for one enumerated HID interface."""

    path: bytes
    vendor_id: int | None = None
    product_id: int | None = None
    usage_page: int | None = None
    usage: int | None = None
    bus_type: int | None = None
    interface_number: int | None = None

    @property
    def selector(self) -> str:
        try:
            path = os.fsdecode(self.path)
            if os.fsencode(path) != self.path:
                raise ValueError("path does not round-trip")
        except (UnicodeError, ValueError) as exc:
            raise HidApiEnumerationError(
                "HID interface path cannot be represented without loss"
            ) from exc
        return path


def _validate_filter(name: str, value: int) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 0xFFFF:
        raise ValueError(f"invalid HID {name} filter")


def _optional_integer(entry: Mapping[str, object], name: str, *, minimum: int = 0) -> int | None:
    value = entry.get(name)
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= 0xFFFF:
        raise HidApiEnumerationError(f"HID enumeration returned an invalid {name}")
    return value


def _path_bytes(value: object) -> bytes | None:
    if isinstance(value, bytes):
        return value or None
    if isinstance(value, str):
        return os.fsencode(value) or None
    return None


def _matches_filter(entry: Mapping[str, object], name: str, value: int | None) -> bool:
    if value is None or value == 0 and name in ("vendor_id", "product_id"):
        return True
    candidate = entry.get(name)
    return type(candidate) is int and candidate == value


def enumerate_interfaces(
    hid_module: _HidApiBinding,
    *,
    vendor_id: int = 0,
    product_id: int = 0,
    usage_page: int | None = None,
    usage: int | None = None,
) -> list[HidInterface]:
    """Enumerate generic HID interfaces, optionally filtering by HID metadata."""
    for name, identifier in (("vendor_id", vendor_id), ("product_id", product_id)):
        _validate_filter(name, identifier)
    for name, metadata_filter in (("usage_page", usage_page), ("usage", usage)):
        if metadata_filter is not None:
            _validate_filter(name, metadata_filter)

    interfaces = []
    for entry in _enumerate_devices(hid_module, vendor_id, product_id):
        if not all(
            _matches_filter(entry, name, value)
            for name, value in (
                ("vendor_id", vendor_id),
                ("product_id", product_id),
                ("usage_page", usage_page),
                ("usage", usage),
            )
        ):
            continue
        path = _path_bytes(entry.get("path"))
        if path is None:
            continue
        interfaces.append(
            HidInterface(
                path=path,
                vendor_id=_optional_integer(entry, "vendor_id"),
                product_id=_optional_integer(entry, "product_id"),
                usage_page=_optional_integer(entry, "usage_page"),
                usage=_optional_integer(entry, "usage"),
                bus_type=_optional_integer(entry, "bus_type", minimum=-1),
                interface_number=_optional_integer(entry, "interface_number", minimum=-1),
            )
        )
    return interfaces


def _open_interface_on_device(device: _HidDevice, interface: HidInterface) -> None:
    """Open one enumerated interface on an already-created binding device."""
    _open_device(device, interface.path)


def search_interfaces(
    filters: HidFilter | None = None, *, binding: _HidApiBinding | None = None
) -> list[HidInterface]:
    """List unopened HID interfaces without interpreting their protocol."""
    if filters is not None and not isinstance(filters, HidFilter):
        raise ValueError("filters must be a HidFilter")
    criteria = filters if filters is not None else HidFilter()
    interfaces = enumerate_interfaces(
        binding if binding is not None else _load_binding(),
        vendor_id=criteria.vendor_id if criteria.vendor_id is not None else 0,
        product_id=criteria.product_id if criteria.product_id is not None else 0,
        usage_page=criteria.usage_page,
        usage=criteria.usage,
    )
    if criteria.selector is None:
        return interfaces
    return [interface for interface in interfaces if interface.selector == criteria.selector]


def open_interface(interface: HidInterface, *, binding: _HidApiBinding | None = None) -> HidHandle:
    """Create and open a module-owned handle; the caller owns its close().

    Native calls are synchronous and have no bounded-wait guarantee.
    """
    if not isinstance(interface, HidInterface):
        raise ValueError("interface must be a HidInterface")
    if not isinstance(interface.path, bytes) or not interface.path:
        raise ValueError("HID interface path must be nonempty bytes")
    device = _create_binding_device(binding if binding is not None else _load_binding())
    try:
        _open_interface_on_device(device, interface)
    except BaseException as exc:
        try:
            device.close()
        except BaseException as cleanup_error:
            raise exc from cleanup_error
        raise
    return HidHandle(device)
