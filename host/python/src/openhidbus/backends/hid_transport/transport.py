# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
"""Thin HID handle wrapper, binding protocols, and internal setup."""

from __future__ import annotations

import sys
from collections.abc import Iterable, Mapping
from importlib import import_module
from typing import Protocol, cast

from openhidbus.backends.hid_transport.errors import HidApiBindingError


class _HidDevice(Protocol):
    def open_path(self, path: bytes) -> None: ...

    def get_feature_report(self, report_id: int, max_length: int) -> Iterable[int]: ...

    def send_feature_report(self, report: bytes) -> int: ...

    def get_report_descriptor(self) -> Iterable[int]: ...

    def write(self, report: bytes) -> int: ...

    def read(self, size: int, timeout_ms: int = 0) -> Iterable[int]: ...

    def close(self) -> None: ...


class HidHandle:
    """Opened HID interface; delegates native calls without retries or policy.

    Callers serialize all operations, including close, on one handle.
    Repeated close is not guaranteed idempotent; do not reuse a handle after
    attempting to close it, even if close raises.
    """

    def __init__(self, device: _HidDevice) -> None:
        self._device = device

    def read(self, size: int, timeout_ms: int = 0) -> bytes:
        return bytes(self._device.read(size, timeout_ms))

    def write(self, report: bytes) -> int:
        return self._device.write(report)

    def get_feature_report(self, report_id: int, max_length: int) -> bytes:
        return bytes(self._device.get_feature_report(report_id, max_length))

    def send_feature_report(self, report: bytes) -> int:
        return self._device.send_feature_report(report)

    def get_report_descriptor(self) -> bytes:
        return bytes(self._device.get_report_descriptor())

    def close(self) -> None:
        self._device.close()


class _HidApiBinding(Protocol):
    def enumerate(
        self, vendor_id: int = 0, product_id: int = 0
    ) -> Iterable[Mapping[str, object]]: ...

    def device(self) -> _HidDevice: ...


def _load_binding() -> _HidApiBinding:
    """Load the available cross-platform Python HIDAPI binding."""
    if sys.platform == "linux":
        binding_name = "hidraw"
    else:
        binding_name = "hid"
    try:
        binding = import_module(binding_name)
    except ImportError as exc:
        raise HidApiBindingError(
            f"The {binding_name} Python HIDAPI binding is not installed"
        ) from exc

    if not callable(getattr(binding, "enumerate", None)) or not callable(
        getattr(binding, "device", None)
    ):
        raise HidApiBindingError(
            f"The {binding_name} Python HIDAPI binding is incomplete",
            incomplete=True,
        )
    return cast(_HidApiBinding, binding)


def _enumerate_devices(
    hid_module: _HidApiBinding,
    vendor_id: int = 0,
    product_id: int = 0,
) -> Iterable[Mapping[str, object]]:
    return hid_module.enumerate(vendor_id, product_id)


def _create_binding_device(hid_module: _HidApiBinding) -> _HidDevice:
    return hid_module.device()


def _open_device(device: _HidDevice, path: bytes) -> None:
    device.open_path(path)
