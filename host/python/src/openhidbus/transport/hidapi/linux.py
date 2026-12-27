"""Linux USB reset and cooperative ownership lock for a direct HID session."""

import fcntl
import hashlib
import os
from pathlib import Path
import re
import time

from ...errors import OpenHidBusError, TransportError, _cleanup_preserving_error
from .adapter import HidAdapter
from .backend import Candidate, HidModule, _LINUX_INTERFACE, _LINUX_USB_SYSFS, enumerate_candidates

_USBDEVFS_RESET = 0x5514
_SYSFS_PATH = re.compile(rb"[0-9]+-[0-9]+(?:\.[0-9]+)*:[0-9]+\.[0-9]+")
_LOCK_DIRECTORY = Path("/run/lock")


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
        raise OpenHidBusError("USB adapter reset failed") from exc
    finally:
        os.close(descriptor)


def _acquire_adapter_lock(interface_path: bytes) -> int:
    if not _LINUX_INTERFACE.fullmatch(interface_path):
        raise OpenHidBusError("cooperative adapter locking requires a Linux HID path")
    key = hashlib.sha256(interface_path).hexdigest()
    path = _LOCK_DIRECTORY / f"openhidbus-{key}.lock"
    try:
        descriptor = os.open(
            path,
            os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW,
            0o600,
        )
    except OSError as exc:
        raise OpenHidBusError(
            "cannot open the per-adapter lock; check /run/lock permissions"
        ) from exc
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(descriptor)
        raise OpenHidBusError(
            "another cooperating OpenHIDBus client owns this adapter"
        ) from None
    except OSError as exc:
        os.close(descriptor)
        raise TransportError("failed to acquire adapter ownership lock") from exc
    return descriptor


def _release_lock(descriptor: int) -> None:
    try:
        os.close(descriptor)
    except OSError as exc:
        raise TransportError("failed to release adapter ownership lock") from exc


def open_direct_adapter(
    hid_module: HidModule,
    candidate: Candidate,
    spi_cs_polarity_mask: int,
    *,
    timeout_seconds: float = 10.0,
) -> HidAdapter:
    """Lock cooperatively, reset exactly once, and return a changed-session adapter."""
    if not _LINUX_INTERFACE.fullmatch(candidate.path):
        raise OpenHidBusError("USB reset is supported only for Linux USB HID paths")
    descriptor = _acquire_adapter_lock(candidate.path)
    try:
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
                    adapter._take_ownership_lock(descriptor)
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
    except BaseException as exc:
        _cleanup_preserving_error(lambda: _release_lock(descriptor), exc)
        raise
