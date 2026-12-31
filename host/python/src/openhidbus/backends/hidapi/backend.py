# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Opened HIDAPI backend handle and shared device lifecycle."""

import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from threading import TIMEOUT_MAX, Condition, Lock
from time import monotonic
from typing import cast

from openhidbus.backends.api import (
    DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
    DiscoveryDeadlineExpired,
    SystemResetAuthorization,
    SystemResetOutcome,
)
from openhidbus.backends.channels import (
    HidChannel,
    HidChannels,
    _require_output_safety,
    validate_total_wait_allowance,
)
from openhidbus.backends.hidapi.descriptor import (
    read_report_declarations,
    validate_report_declarations,
)
from openhidbus.backends.hidapi.transport import (
    Candidate,
    HidDevice,
    HidFeatureDevice,
    read_feature_report,
    read_report_descriptor,
)
from openhidbus.backends.native import NativeCallPool, NativeWorkerBusyError
from openhidbus.codecs import DeviceIdentity, SystemStatus, _validate_reset_ready
from openhidbus.errors import (
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
    _attach,
    _cleanup_preserving_error,
)

_BUS_IO_LIMITATION = (
    "HIDAPI discovery is read-only; request bus I/O with bus_io=True after "
    "the backend can establish the required output-safety guarantees"
)
_DISCOVERY_TIMEOUT_S = 10.0
_NATIVE_FEATURE_TIMEOUT_S = 5.0
_NATIVE_WRITE_TIMEOUT_S = 5.0
_NATIVE_READ_TIMEOUT_S = 1.0
_ZERO_CLOSE_CLEANUP_GRACE_S = 0.01


def _new_discovery_deadline() -> float:
    return monotonic() + _DISCOVERY_TIMEOUT_S


def _check_discovery_deadline(deadline: float | None) -> None:
    if deadline is not None and monotonic() >= deadline:
        raise DiscoveryDeadlineExpired("HID adapter discovery deadline expired")


def _close_device(device: HidFeatureDevice) -> None:
    try:
        device.close()
    except TransportError:
        raise
    except OSError as exc:
        raise TransportError("failed to close HID interface") from exc


def _close_devices(devices: tuple[HidFeatureDevice, ...]) -> None:
    errors: list[BaseException] = []
    seen: set[int] = set()
    for device in devices:
        if id(device) in seen:
            continue
        seen.add(id(device))
        try:
            _close_device(device)
        except BaseException as exc:
            errors.append(exc)
    if errors:
        if len(errors) > 1:
            _attach(errors[0], "cleanup_errors", tuple(errors[1:]))
        raise errors[0]


class HidApiBackend:
    """Opened HID interface with validated identity and generic streams."""

    def __init__(
        self,
        device: HidDevice,
        identity: DeviceIdentity,
        path: bytes,
        *,
        bus_io: bool = False,
        total_wait_allowance_ms: int = DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
        discovery_deadline: float | None = None,
        native_pool: NativeCallPool | None = None,
    ) -> None:
        validate_total_wait_allowance(total_wait_allowance_ms)
        self._device = device
        self.identity = identity
        self._path = path
        self._closed = False
        self._device_lock = Lock()
        self._native_condition = Condition()
        self._close_lock = Lock()
        self._close_attempted = False
        self._close_error: BaseException | None = None
        self._reset_lock = Lock()
        self._reset_owned = False
        self._native_pool = native_pool or NativeCallPool()
        self._data_report_ids = frozenset(
            data_id
            for report_ids in (identity.i2c_report_ids(), identity.spi_report_ids())
            for _, data_id in report_ids
        )
        self._bus_io = bus_io
        self._write_discovery_done = bus_io
        self._supports_output_input_initiation_ordering = (
            getattr(device, "supports_output_input_initiation_ordering", False) is True
        )
        self._supports_clean_traffic_boundary = (
            getattr(device, "supports_clean_traffic_boundary", False) is True
        )
        self._total_wait_allowance_ms = total_wait_allowance_ms
        self._discovery_deadline = discovery_deadline
        self._channels: HidChannels | None = None
        self._eligible_report_ids: frozenset[int] = frozenset()

    def __enter__(self) -> "HidApiBackend":
        if self._closed:
            raise ValueError("adapter is closed")
        return self

    def __exit__(self, exc_type: object, exc: BaseException | None, traceback: object) -> None:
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

    def diagnostic_feature_report(self, report_id: int) -> bytes:
        """Read failure INFO on capacity reserved from normal management."""
        if (
            not isinstance(report_id, int)
            or isinstance(report_id, bool)
            or not 1 <= report_id <= 0xFF
        ):
            raise ValueError("invalid Feature report ID")
        return self._read_feature(report_id, diagnostic=True)

    def request_system_reset(self, authorization: SystemResetAuthorization) -> SystemResetOutcome:
        """Submit one authorized System Reset Feature write, without replay."""
        if not isinstance(authorization, SystemResetAuthorization):
            raise ValueError("validated System Reset authorization is required")
        if not authorization.no_prior_reset_can_arrive:
            raise UnsupportedOperationError(
                "System Reset requires exclusion of every prior reset write"
            )
        if not authorization.board_wide_reset_safe:
            raise UnsupportedOperationError(
                "System Reset requires board-wide physical safety evidence"
            )
        with self._reset_lock:
            if self._closed:
                raise TransportError("HID session is closed")
            if self._reset_owned:
                raise UnsupportedOperationError("System Reset is already owned")
            self._complete_protocol_write_discovery()
            if SystemStatus.from_report(self.feature_report(0x02)) is not SystemStatus.READY:
                raise UnsupportedOperationError("adapter is already rebooting")
            if self._channels is not None:
                self._channels.begin_reset_barrier()
            self._reset_owned = True
            report = bytearray(64)
            report[0] = 0x02
            report[1] = 0x01
            try:
                written = self._native_pool.management.invoke(
                    lambda: self._send_feature_report(bytes(report)),
                    _NATIVE_FEATURE_TIMEOUT_S,
                )
                if written != len(report):
                    raise OSError("short HID Feature write")
            except BaseException as exc:
                return SystemResetOutcome(
                    None,
                    self.identity.session_id,
                    self.selector,
                    self.identity,
                    exc,
                )
            return SystemResetOutcome(
                True,
                self.identity.session_id,
                self.selector,
                self.identity,
            )

    def _complete_protocol_write_discovery(self) -> None:
        if self._write_discovery_done:
            return
        raw = self._native_pool.management.invoke(
            self._read_report_descriptor,
            _NATIVE_FEATURE_TIMEOUT_S,
        )
        validate_report_declarations(read_report_declarations(raw), self.identity)
        self._write_discovery_done = True

    def _read_report_descriptor(self) -> bytes:
        with self._device_lock:
            return read_report_descriptor(self._device)

    def _send_feature_report(self, report: bytes) -> int:
        try:
            send = cast(
                Callable[[bytes], int],
                self._device.send_feature_report,
            )
        except AttributeError as exc:
            raise UnsupportedOperationError("HID backend cannot write Feature reports") from exc
        with self._device_lock:
            return send(report)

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

    def channel(self, report_id: int, max_message_size: int, operation_ms: int) -> HidChannel:
        """Return a generic serialized data stream in a live session."""
        if self._closed:
            raise TransportError("HID session is closed")
        if self._channels is None:
            raise UnsupportedOperationError(_BUS_IO_LIMITATION)
        if report_id not in self._eligible_report_ids:
            raise ValueError("data report is not advertised by Device Identity")
        return self._channels.channel(report_id, max_message_size, operation_ms)

    def complete_discovery(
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
            _require_output_safety(
                self._supports_output_input_initiation_ordering,
                self._supports_clean_traffic_boundary,
            )
            self._channels = HidChannels(
                self,
                supports_output_input_initiation_ordering=(
                    self._supports_output_input_initiation_ordering
                ),
                supports_clean_traffic_boundary=self._supports_clean_traffic_boundary,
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
        deadline = self._boottime() + _NATIVE_WRITE_TIMEOUT_S
        return self._write_report_with_deadline(report, deadline)

    def _write_report_with_deadline(
        self,
        report: bytes,
        deadline: float,
        *,
        on_start: Callable[[], None] | None = None,
    ) -> int:
        if self._closed:
            raise OSError("HID interface is closed")
        if len(report) != 64 or report[0] not in self._data_report_ids:
            raise ValueError("invalid HID Output report")

        def write() -> int:
            if on_start is not None:
                on_start()
            with self._device_lock:
                return self._device.write(report)

        return self._native_pool.output.invoke(
            write,
            _NATIVE_WRITE_TIMEOUT_S,
            remaining=lambda: deadline - self._boottime(),
        )

    def _read_report(self, size: int, timeout_ms: int) -> bytes:
        return self._read_report_with_deadline(
            size, timeout_ms, self._boottime() + _NATIVE_READ_TIMEOUT_S
        )

    def _read_report_with_deadline(self, size: int, timeout_ms: int, deadline: float) -> bytes:
        if self._closed:
            raise OSError("HID interface is closed")

        def read() -> bytes:
            with self._device_lock:
                return bytes(self._device.read(size, timeout_ms))

        return self._native_pool.input.invoke(
            read,
            _NATIVE_READ_TIMEOUT_S,
            remaining=lambda: deadline - self._boottime(),
        )

    def _read_feature(self, report_id: int, *, diagnostic: bool = False) -> bytes:
        _check_discovery_deadline(self._discovery_deadline)
        channels = self._channels
        if channels is not None:
            channels.check_info_deadline(report_id + 1)
        discovery_remaining: Callable[[], float] | None = None
        if self._discovery_deadline is not None:
            discovery_deadline = self._discovery_deadline

            def discovery_remaining() -> float:
                return discovery_deadline - monotonic()

        worker = self._native_pool.diagnostic if diagnostic else self._native_pool.management

        def read() -> bytes:
            if diagnostic and not self._device_lock.acquire(blocking=False):
                raise NativeWorkerBusyError(
                    "diagnostic INFO was not attempted because native HID access is busy"
                )
            if not diagnostic:
                self._device_lock.acquire()
            try:
                return read_feature_report(self._device, report_id)
            finally:
                self._device_lock.release()

        report = worker.invoke(
            read,
            _NATIVE_FEATURE_TIMEOUT_S,
            remaining=discovery_remaining,
        )
        if channels is not None:
            channels.check_info_deadline(report_id + 1)
        _check_discovery_deadline(self._discovery_deadline)
        return report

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
            raise UnsupportedOperationError("bus I/O requires a suspend-inclusive monotonic clock")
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
            self._closed = True
            channel_error: BaseException | None = None
            if self._channels is not None:
                try:
                    self._channels.close()
                except BaseException as exc:
                    channel_error = exc

            def close_devices() -> None:
                with self._device_lock:
                    _close_devices((self._device,))

            self._native_pool.close(close_devices)
            self._wait_native_closed(deadline)
            self._close_attempted = True
            if channel_error is not None:
                self._close_error = channel_error
                raise channel_error
        finally:
            self._close_lock.release()

    def _wait_native_closed(self, deadline: float | None) -> None:
        """Wait for native workers to finish closing, or report them still active."""
        active = (
            "native HID I/O is still active; the interface remains open "
            "and operation completion may be unknown"
        )
        while True:
            remaining = None if deadline is None else max(0.0, deadline - monotonic())
            if remaining == 0:
                if self._native_pool.wait_closed(_ZERO_CLOSE_CLEANUP_GRACE_S):
                    return
                raise TimeoutError(active)
            if self._native_pool.wait_closed(0.05 if remaining is None else min(0.05, remaining)):
                return
            if deadline is not None and monotonic() >= deadline:
                raise TimeoutError(active)
            with self._native_condition:
                self._native_condition.wait(0)
