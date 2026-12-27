"""Linux USB reset and direct HID session reopening."""

import fcntl
import os
import re
import time
from pathlib import Path

from ...errors import OpenHidBusError, TransportError, _cleanup_preserving_error
from .adapter import HidAdapter
from .backend import (
    _LINUX_INTERFACE,
    _LINUX_USB_SYSFS,
    Candidate,
    HidModule,
    enumerate_candidates,
)

_USBDEVFS_RESET = 0x5514
_SYSFS_PATH = re.compile(rb"[0-9]+-[0-9]+(?:\.[0-9]+)*:[0-9]+\.[0-9]+")


def _usb_device_node(interface_path: bytes) -> Path:
    if not _SYSFS_PATH.fullmatch(interface_path):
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


def open_direct_adapter(
    hid_module: HidModule,
    candidate: Candidate,
    spi_cs_polarity_mask: int,
    *,
    timeout_seconds: float = 10.0,
) -> HidAdapter:
    """Reset once, then return an adapter reporting a changed session."""
    if not _LINUX_INTERFACE.fullmatch(candidate.path):
        raise OpenHidBusError("USB reset is supported only for Linux USB HID paths")
    from .adapter import _open_candidate

    with _open_candidate(hid_module, candidate) as previous_session:
        previous_session_id = previous_session.identity.session_id
    _reset_usb_device(candidate.path)

    deadline = time.clock_gettime(time.CLOCK_BOOTTIME) + timeout_seconds
    last_error: Exception | None = None
    while time.clock_gettime(time.CLOCK_BOOTTIME) < deadline:
        candidates = enumerate_candidates(hid_module)
        if any(item.path == candidate.path for item in candidates):
            try:
                adapter = _open_candidate(
                    hid_module,
                    candidate,
                    bus_io=True,
                    expected_spi_cs_high=spi_cs_polarity_mask,
                )
            except (OpenHidBusError, TransportError, OSError, ValueError) as exc:
                last_error = exc
                time.sleep(0.1)
                continue
            if adapter.identity.session_id != previous_session_id:
                return adapter
            adapter.close()
            last_error = OpenHidBusError(
                "adapter returned with the previous session ID"
            )
            time.sleep(0.1)
    error = OpenHidBusError(
        "adapter did not return with a new session after USB reset"
    )
    if last_error is not None:
        raise error from last_error
    raise error
