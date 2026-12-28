"""Raw HID session, lifetime, and generic channel access."""

import sys
import time
from collections.abc import Iterable
from importlib import import_module
from typing import cast

from openhidbus.errors import (
    TransportError,
    UnsupportedOperationError,
    _cleanup_preserving_error,
)
from openhidbus.transport.backend import (
    Candidate,
    HidDevice,
    HidModule,
    enumerate_candidates,
    read_feature_report,
    select_candidate,
)
from openhidbus.transport.channels import HidChannel, HidChannels
from openhidbus.transport.protocol import DeviceIdentity, _validate_reset_ready

_BUS_IO_LIMITATION = (
    "HIDAPI discovery is read-only; reopen with reset_usb_on_start=True "
    "or explicitly allow unverified_bus_io=True"
)


def _close_device(device: HidDevice) -> None:
    try:
        device.close()
    except OSError as exc:
        raise TransportError("failed to close HID interface") from exc


class HidSession:
    """Opened HID interface with validated identity and generic streams."""

    def __init__(
        self,
        device: HidDevice,
        identity: DeviceIdentity,
        path: bytes,
        *,
        bus_io: bool = False,
        unverified_bus_io: bool = False,
    ) -> None:
        self._device = device
        self.identity = identity
        self._path = path
        self._closed = False
        self._data_report_ids = frozenset(
            data_id
            for report_ids in (identity.i2c_report_ids(), identity.spi_report_ids())
            for _, data_id in report_ids
        )
        self._channels = (
            HidChannels(self, unverified=unverified_bus_io) if bus_io else None
        )

    def __enter__(self) -> "HidSession":
        if self._closed:
            raise ValueError("adapter is closed")
        return self

    def __exit__(
        self, exc_type: object, exc: BaseException | None, traceback: object
    ) -> None:
        _cleanup_preserving_error(self.close, exc)

    @property
    def selector(self) -> str:
        return f"path:{self._path.hex()}"

    @property
    def closed(self) -> bool:
        return self._closed

    def feature_report(self, report_id: int) -> bytes:
        """Read one canonical Feature report from the opened adapter."""
        if (
            not isinstance(report_id, int)
            or isinstance(report_id, bool)
            or not 1 <= report_id <= 0xFF
        ):
            raise ValueError("invalid Feature report ID")
        return self._read_feature(report_id)

    def channel(
        self, report_id: int, max_message_size: int, operation_ms: int
    ) -> HidChannel:
        """Return a generic serialized data stream in a live session."""
        if self._channels is None:
            raise UnsupportedOperationError(_BUS_IO_LIMITATION)
        if report_id not in self._data_report_ids:
            raise ValueError("data report is not advertised by Device Identity")
        return self._channels.channel(report_id, max_message_size, operation_ms)

    def _write_report(self, report: bytes) -> int:
        if self._closed:
            raise OSError("HID interface is closed")
        if len(report) != 64 or report[0] not in self._data_report_ids:
            raise ValueError("invalid HID Output report")
        return self._device.write(report)

    def _read_report(self, size: int, timeout_ms: int) -> Iterable[int]:
        if self._closed:
            raise OSError("HID interface is closed")
        return self._device.read(size, timeout_ms)

    def _read_feature(self, report_id: int) -> bytes:
        return read_feature_report(self._device, report_id)

    @staticmethod
    def _boottime() -> float:
        clock = getattr(time, "CLOCK_BOOTTIME", None)
        if clock is None:
            return time.monotonic()
        return time.clock_gettime(clock)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        _close_device(self._device)


def _load_hid() -> HidModule:
    try:
        return cast(HidModule, import_module("hid"))
    except ImportError as exc:
        raise UnsupportedOperationError(
            "HID access requires the optional hidapi dependency; "
            "install openhidbus[hid]"
        ) from exc


def discover_selectors() -> tuple[str, ...]:
    """List HID interface candidates without opening them."""
    return tuple(candidate.selector for candidate in enumerate_candidates(_load_hid()))


def open_session(
    selector: str | None = None,
    *,
    reset_usb_on_start: bool = False,
    unverified_bus_io: bool = False,
) -> HidSession:
    """Open read-only, reset explicitly, or allow unverified bus I/O."""
    if not isinstance(reset_usb_on_start, bool):
        raise ValueError("reset_usb_on_start must be a boolean")
    if not isinstance(unverified_bus_io, bool):
        raise ValueError("unverified_bus_io must be a boolean")
    if reset_usb_on_start and unverified_bus_io:
        raise ValueError("reset_usb_on_start and unverified_bus_io are mutually exclusive")
    hid_module = _load_hid()
    candidate = select_candidate(enumerate_candidates(hid_module), selector)
    if reset_usb_on_start:
        if sys.platform != "linux":
            raise UnsupportedOperationError(
                "explicit USB-reset bus access is supported only on Linux"
            )
        from openhidbus.transport.linux import open_direct_session

        return open_direct_session(hid_module, candidate)
    if unverified_bus_io:
        return _open_candidate(hid_module, candidate, bus_io=True, unverified_bus_io=True)
    return _open_candidate(hid_module, candidate)


def _open_candidate(
    hid_module: HidModule,
    candidate: Candidate,
    *,
    bus_io: bool = False,
    unverified_bus_io: bool = False,
) -> HidSession:
    try:
        device = hid_module.device()
    except OSError as exc:
        raise TransportError("failed to create HID device") from exc
    try:
        try:
            device.open_path(candidate.path)
        except OSError as exc:
            message = "failed to open HID interface"
            if sys.platform == "linux":
                message += (
                    "; verify access to the selected /dev/hidraw* node"
                )
            raise TransportError(message) from exc
        identity = _discover(device)
    except BaseException as exc:
        _cleanup_preserving_error(lambda: _close_device(device), exc)
        raise
    try:
        return HidSession(
            device,
            identity,
            candidate.path,
            bus_io=bus_io,
            unverified_bus_io=unverified_bus_io,
        )
    except BaseException as exc:
        _cleanup_preserving_error(lambda: _close_device(device), exc)
        raise


def _discover(device: HidDevice) -> DeviceIdentity:
    identity = DeviceIdentity.from_report(read_feature_report(device, 0x01))
    _validate_reset_ready(read_feature_report(device, 0x02))
    return identity
