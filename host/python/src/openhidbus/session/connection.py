# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Raw HID session, lifetime, and generic channel access."""

import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from importlib import import_module
from threading import TIMEOUT_MAX, Condition, Lock
from time import monotonic
from typing import cast

from openhidbus.backends.descriptor import (
    read_report_declarations,
    validate_report_declarations,
)
from openhidbus.backends.hidapi import (
    Candidate,
    HidDevice,
    HidModule,
    enumerate_candidates,
    read_feature_report,
    read_report_descriptor,
    select_candidate,
    validate_usb_interface,
)
from openhidbus.codecs import DeviceIdentity, SystemStatus, _validate_reset_ready
from openhidbus.errors import (
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
    _cleanup_preserving_error,
)
from openhidbus.session.channels import (
    DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
    HidChannel,
    HidChannels,
    validate_total_wait_allowance,
)
from openhidbus.session.reset import require_reset_safety

_BUS_IO_LIMITATION = (
    "HIDAPI discovery is read-only; explicitly allow unverified_bus_io=True "
    "and complete adapter discovery before channel access"
)
_DISCOVERY_TIMEOUT_S = 10.0


def _new_discovery_deadline() -> float:
    return monotonic() + _DISCOVERY_TIMEOUT_S


def _check_discovery_deadline(deadline: float | None) -> None:
    if deadline is not None and monotonic() >= deadline:
        raise TransportError("HID adapter discovery deadline expired")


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
        total_wait_allowance_ms: int = DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
        discovery_deadline: float | None = None,
    ) -> None:
        validate_total_wait_allowance(total_wait_allowance_ms)
        self._device = device
        self.identity = identity
        self._path = path
        self._closed = False
        self._native_condition = Condition()
        self._native_active = 0
        self._close_lock = Lock()
        self._close_attempted = False
        self._close_error: BaseException | None = None
        self._data_report_ids = frozenset(
            data_id
            for report_ids in (identity.i2c_report_ids(), identity.spi_report_ids())
            for _, data_id in report_ids
        )
        self._bus_io = bus_io
        self._unverified_bus_io = unverified_bus_io
        self._total_wait_allowance_ms = total_wait_allowance_ms
        self._discovery_deadline = discovery_deadline
        self._channels: HidChannels | None = None
        self._eligible_report_ids: frozenset[int] = frozenset()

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
        return Candidate(self._path).selector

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
        with self.info_operation(report_id):
            report = self._read_feature(report_id)
            if report_id == 0x02 and SystemStatus.from_report(report) is SystemStatus.REBOOTING:
                self.fail_identity(
                    SessionMismatchError("adapter is rebooting; rediscovery is required")
                )
            return report

    @contextmanager
    def info_operation(self, report_id: int) -> Iterator[None]:
        """Keep an INFO observation and its consumer ordered with channel work."""
        if (
            self._channels is not None
            and isinstance(report_id, int)
            and not isinstance(report_id, bool)
            and report_id + 1 in self._data_report_ids
        ):
            with self._channels.info_operation(report_id + 1):
                yield
        else:
            yield

    def channel(
        self, report_id: int, max_message_size: int, operation_ms: int
    ) -> HidChannel:
        """Return a generic serialized data stream in a live session."""
        if self._closed:
            raise TransportError("HID session is closed")
        if self._channels is None:
            raise UnsupportedOperationError(_BUS_IO_LIMITATION)
        if report_id not in self._eligible_report_ids:
            raise ValueError("data report is not advertised by Device Identity")
        return self._channels.channel(report_id, max_message_size, operation_ms)

    def _complete_discovery(
        self, eligible_report_ids: frozenset[int], unresolved_resets: frozenset[int]
    ) -> None:
        if self._closed:
            raise ValueError("adapter is closed")
        _validate_reset_ready(self._read_feature(0x02))
        if not eligible_report_ids <= self._data_report_ids:
            raise ValueError("eligible channel is not advertised by Device Identity")
        if not unresolved_resets <= eligible_report_ids:
            raise ValueError("unresolved reset belongs to an ineligible channel")
        _check_discovery_deadline(self._discovery_deadline)
        self._eligible_report_ids = eligible_report_ids
        if self._bus_io:
            self._channels = HidChannels(
                self,
                unverified=self._unverified_bus_io,
                total_wait_allowance_ms=self._total_wait_allowance_ms,
            )
            for report_id in unresolved_resets:
                self._channels.invalidate_observed_channel(report_id, unresolved_reset=True)
        self._discovery_deadline = None

    def fail_identity(self, error: SessionMismatchError) -> None:
        """Invalidate channel use after an INFO session mismatch."""
        if self._channels is not None:
            self._channels._fail_session(error)

    def invalidate_info(
        self, report_id: int, *, if_no_pending: bool = False, unresolved_reset: bool = False
    ) -> None:
        """Invalidate a channel after a relevant INFO observation."""
        if self._channels is not None and report_id + 1 in self._data_report_ids:
            self._channels.invalidate_observed_channel(
                report_id + 1, if_no_pending=if_no_pending, unresolved_reset=unresolved_reset
            )

    def _write_report(self, report: bytes) -> int:
        with self._native_operation(OSError):
            if len(report) != 64 or report[0] not in self._data_report_ids:
                raise ValueError("invalid HID Output report")
            return self._device.write(report)

    def _read_report(self, size: int, timeout_ms: int) -> bytes:
        with self._native_operation(OSError):
            return bytes(self._device.read(size, timeout_ms))

    def _read_feature(self, report_id: int) -> bytes:
        _check_discovery_deadline(self._discovery_deadline)
        channels = self._channels
        if channels is not None:
            channels.check_info_deadline(report_id + 1)
        with self._native_operation(TransportError):
            report = read_feature_report(self._device, report_id)
        if channels is not None:
            channels.check_info_deadline(report_id + 1)
        _check_discovery_deadline(self._discovery_deadline)
        return report

    @contextmanager
    def _native_operation(self, closed_error: type[Exception]) -> Iterator[None]:
        with self._native_condition:
            if self._closed:
                raise closed_error("HID interface is closed")
            self._native_active += 1
        try:
            yield
        finally:
            with self._native_condition:
                self._native_active -= 1
                self._native_condition.notify_all()

    @staticmethod
    def _boottime() -> float:
        if sys.platform == "win32":
            try:
                info = time.get_clock_info("perf_counter")
                if (
                    info.implementation != "QueryPerformanceCounter()"
                    or not info.monotonic
                    or info.adjustable
                ):
                    raise UnsupportedOperationError(
                        "bus I/O requires a suspend-inclusive monotonic clock"
                    )
                return time.perf_counter()
            except (OSError, ValueError, AttributeError) as exc:
                raise UnsupportedOperationError(
                    "suspend-inclusive monotonic clock is unavailable"
                ) from exc

        clock_name = "CLOCK_MONOTONIC_RAW" if sys.platform == "darwin" else "CLOCK_BOOTTIME"
        clock = getattr(time, clock_name, None)
        clock_gettime = cast(Callable[[int], float] | None, getattr(time, "clock_gettime", None))
        if clock is None or clock_gettime is None:
            raise UnsupportedOperationError(
                "bus I/O requires a suspend-inclusive monotonic clock"
            )
        try:
            return clock_gettime(clock)
        except (OSError, ValueError) as exc:
            raise UnsupportedOperationError(
                "suspend-inclusive monotonic clock is unavailable"
            ) from exc

    def close(self, *, native_wait_timeout: float | None = None) -> None:
        """Close after native I/O ends, optionally bounding close coordination."""
        if native_wait_timeout is not None and (
            not isinstance(native_wait_timeout, (int, float))
            or isinstance(native_wait_timeout, bool)
            or not 0 <= native_wait_timeout <= TIMEOUT_MAX
        ):
            raise ValueError("native_wait_timeout must be finite and nonnegative")
        deadline = None if native_wait_timeout is None else monotonic() + native_wait_timeout
        if native_wait_timeout is None:
            self._close_lock.acquire()
        elif not self._close_lock.acquire(timeout=native_wait_timeout):
            raise TimeoutError(
                "another HID close is still in progress; the interface may remain open"
            )
        try:
            if self._close_attempted:
                if self._close_error is not None:
                    raise self._close_error
                return
            with self._native_condition:
                self._closed = True
            if self._channels is not None:
                self._channels.close()
            with self._native_condition:
                remaining = None if deadline is None else max(0.0, deadline - monotonic())
                if not self._native_condition.wait_for(
                    lambda: self._native_active == 0, timeout=remaining
                ):
                    raise TimeoutError(
                        "native HID I/O is still active; the interface remains open "
                        "and operation completion may be unknown"
                    )
            self._close_attempted = True
            try:
                _close_device(self._device)
            except BaseException as exc:
                self._close_error = exc
                raise
        finally:
            self._close_lock.release()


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
    total_wait_allowance_ms: int = DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
    _discovery_deadline: float | None = None,
) -> HidSession:
    """Open read-only or explicitly allow unverified bus I/O."""
    validate_total_wait_allowance(total_wait_allowance_ms)
    if not isinstance(reset_usb_on_start, bool):
        raise ValueError("reset_usb_on_start must be a boolean")
    if not isinstance(unverified_bus_io, bool):
        raise ValueError("unverified_bus_io must be a boolean")
    if reset_usb_on_start and unverified_bus_io:
        raise ValueError("reset_usb_on_start and unverified_bus_io are mutually exclusive")
    if reset_usb_on_start:
        require_reset_safety()
    if unverified_bus_io:
        HidSession._boottime()
    deadline = _new_discovery_deadline() if _discovery_deadline is None else _discovery_deadline
    _check_discovery_deadline(deadline)
    hid_module = _load_hid()
    _check_discovery_deadline(deadline)
    candidate = select_candidate(enumerate_candidates(hid_module), selector)
    return _open_candidate(
        hid_module, candidate, deadline,
        bus_io=unverified_bus_io, unverified_bus_io=unverified_bus_io,
        total_wait_allowance_ms=total_wait_allowance_ms,
        retain_discovery_deadline=_discovery_deadline is not None,
    )


def _open_candidate(
    hid_module: HidModule,
    candidate: Candidate,
    deadline: float,
    *,
    bus_io: bool = False,
    unverified_bus_io: bool = False,
    total_wait_allowance_ms: int = DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
    retain_discovery_deadline: bool = False,
) -> HidSession:
    _check_discovery_deadline(deadline)
    try:
        device = hid_module.device()
    except OSError as exc:
        raise TransportError("failed to create HID device") from exc
    try:
        _check_discovery_deadline(deadline)
        try:
            device.open_path(candidate.path)
        except OSError as exc:
            message = "failed to open HID interface"
            if sys.platform == "linux":
                message += (
                    "; verify access to the selected /dev/hidraw* node"
                )
            raise TransportError(message) from exc
        _check_discovery_deadline(deadline)
        if bus_io and sys.platform not in ("win32", "darwin"):
            validate_usb_interface(candidate.path)
            _check_discovery_deadline(deadline)
        declarations = (
            read_report_declarations(read_report_descriptor(device)) if bus_io else None
        )
        identity = _discover(device, deadline, check_ready=not bus_io)
        if declarations is not None:
            validate_report_declarations(declarations, identity)
        _check_discovery_deadline(deadline)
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
            total_wait_allowance_ms=total_wait_allowance_ms,
            discovery_deadline=deadline if retain_discovery_deadline else None,
        )
    except BaseException as exc:
        _cleanup_preserving_error(lambda: _close_device(device), exc)
        raise


def _discover(device: HidDevice, deadline: float, *, check_ready: bool = True) -> DeviceIdentity:
    _check_discovery_deadline(deadline)
    identity = DeviceIdentity.from_report(read_feature_report(device, 0x01))
    _check_discovery_deadline(deadline)
    if check_ready:
        _validate_reset_ready(read_feature_report(device, 0x02))
        _check_discovery_deadline(deadline)
    return identity
