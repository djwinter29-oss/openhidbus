# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Linux USB reset primitive; safety authorization belongs to the session."""

import os
import sys
from pathlib import Path

if sys.platform == "linux":
    import fcntl

from openhidbus.backends.hidapi import (
    _LINUX_INTERFACE,
    _LINUX_USB_SYSFS,
)
from openhidbus.errors import (
    OpenHidBusError,
    TransportError,
    UnsupportedOperationError,
    _cleanup_preserving_error,
)

_USBDEVFS_RESET = 0x5514


def _usb_device_node(interface_path: bytes) -> Path:
    if not _LINUX_INTERFACE.fullmatch(interface_path):
        raise OpenHidBusError("Linux direct access requires a USB HID interface path")
    interface = (_LINUX_USB_SYSFS / os.fsdecode(interface_path)).resolve()
    usb_device = interface.parent
    try:
        bus_number = int((usb_device / "busnum").read_text().strip())
        device_number = int((usb_device / "devnum").read_text().strip())
    except (OSError, ValueError) as exc:
        raise OpenHidBusError("cannot resolve the selected USB adapter node") from exc
    if not 1 <= bus_number <= 999 or not 1 <= device_number <= 127:
        raise OpenHidBusError("selected USB adapter has invalid bus/device numbers")
    return Path("/dev/bus/usb") / f"{bus_number:03d}" / f"{device_number:03d}"


def _reset_usb_device(interface_path: bytes) -> None:
    if sys.platform == "linux":
        device_node = _usb_device_node(interface_path)
        try:
            descriptor = os.open(device_node, os.O_RDWR | os.O_CLOEXEC)
        except OSError as exc:
            raise OpenHidBusError(
                "cannot open the adapter USB device for the requested reset; "
                "grant the current user permission to reset the selected USB device"
            ) from exc
        try:
            fcntl.ioctl(descriptor, _USBDEVFS_RESET, 0)
        except OSError as exc:
            error = OpenHidBusError("USB adapter reset failed")
            _cleanup_preserving_error(
                lambda: os.close(descriptor), error, action="USB descriptor close"
            )
            raise error from exc
        try:
            os.close(descriptor)
        except OSError as exc:
            raise TransportError("failed to close USB device descriptor") from exc
    else:
        raise UnsupportedOperationError("USB reset primitive requires Linux")
