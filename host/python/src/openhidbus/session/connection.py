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
    HidFeatureDevice,
    HidModule,
    enumerate_candidates,
    read_feature_report,
    read_feature_report_from,
    read_report_descriptor,
    select_candidate,
)
from openhidbus.backends.hidapi_process import ProcessHidDevice
from openhidbus.codecs import DeviceIdentity, SystemStatus, _validate_reset_ready
from openhidbus.errors import (
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
    _attach,
    _cleanup_preserving_error,
)
from openhidbus.session.channels import (
    DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
    HidChannel,
    HidChannels,
    validate_total_wait_allowance,
)
from openhidbus.session.native import NativeCallPool
from openhidbus.session.reset import SystemResetAuthorization, SystemResetOutcome

_BUS_IO_LIMITATION = (
    "HIDAPI discovery is read-only; explicitly allow unverified_bus_io=True "
    "and complete adapter discovery before channel access"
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
        raise TransportError("HID adapter discovery deadline expired")


def _close_device(device: HidFeatureDevice) -> None:
    try:
        device.close()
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
        native_pool: NativeCallPool | None = None,
        diagnostic_device: HidDevice | None = None,
        diagnostic_feature_reader: Callable[[int], bytes] | None = None,
    ) -> None:
        validate_total_wait_allowance(total_wait_allowance_ms)
        self._device = device
        self._diagnostic_device = diagnostic_device or device
        self._diagnostic_feature_reader = diagnostic_feature_reader
        self.identity = identity
        self._path = path
        self._closed = False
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

    def diagnostic_feature_report(self, report_id: int) -> bytes:
        """Read failure INFO on capacity reserved from normal management."""
        if (
            not isinstance(report_id, int)
            or isinstance(report_id, bool)
            or not 1 <= report_id <= 0xFF
        ):
            raise ValueError("invalid Feature report ID")
        return self._read_feature(report_id, diagnostic=True)

    def request_system_reset(
        self, authorization: SystemResetAuthorization
    ) -> SystemResetOutcome:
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
            lambda: read_report_descriptor(self._device),
            _NATIVE_FEATURE_TIMEOUT_S,
        )
        validate_report_declarations(
            read_report_declarations(raw), self.identity
        )
        self._write_discovery_done = True

    def _send_feature_report(self, report: bytes) -> int:
        try:
            send = cast(
                Callable[[bytes], int],
                self._device.send_feature_report,
            )
        except AttributeError as exc:
            raise UnsupportedOperationError(
                "HID backend cannot write Feature reports"
            ) from exc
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
        deadline = self._boottime() + _NATIVE_WRITE_TIMEOUT_S
        return self._write_report_with_deadline(report, deadline)

    def _write_report_with_deadline(self, report: bytes, deadline: float) -> int:
        if self._closed:
            raise OSError("HID interface is closed")
        if len(report) != 64 or report[0] not in self._data_report_ids:
            raise ValueError("invalid HID Output report")
        return self._native_pool.output.invoke(
            lambda: self._device.write(report),
            _NATIVE_WRITE_TIMEOUT_S,
            remaining=lambda: deadline - self._boottime(),
        )

    def _read_report(self, size: int, timeout_ms: int) -> bytes:
        return self._read_report_with_deadline(
            size, timeout_ms, self._boottime() + _NATIVE_READ_TIMEOUT_S
        )

    def _read_report_with_deadline(
        self, size: int, timeout_ms: int, deadline: float
    ) -> bytes:
        if self._closed:
            raise OSError("HID interface is closed")
        return self._native_pool.input.invoke(
            lambda: bytes(self._device.read(size, timeout_ms)),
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

        worker = (
            self._native_pool.diagnostic
            if diagnostic
            else self._native_pool.management
        )
        device = self._diagnostic_device if diagnostic else self._device

        def read() -> bytes:
            if diagnostic and self._diagnostic_feature_reader is not None:
                return self._diagnostic_feature_reader(report_id)
            return read_feature_report(device, report_id)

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
            self._closed = True
            channel_error: BaseException | None = None
            if self._channels is not None:
                try:
                    self._channels.close()
                except BaseException as exc:
                    channel_error = exc
            def close_devices() -> None:
                _close_devices((self._device, self._diagnostic_device))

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
            if self._native_pool.wait_closed(
                0.05 if remaining is None else min(0.05, remaining)
            ):
                return
            if deadline is not None and monotonic() >= deadline:
                raise TimeoutError(active)
            with self._native_condition:
                self._native_condition.wait(0)


def _load_hid() -> HidModule:
    # On Linux, the hidapi package's "hid" module uses libusb, which reports no
    # usage page and detaches the kernel driver; its "hidraw" module does not.
    if sys.platform == "linux":
        try:
            return cast(HidModule, import_module("hidraw"))
        except ImportError:
            pass
    try:
        return cast(HidModule, import_module("hid"))
    except ImportError as exc:
        raise UnsupportedOperationError(
            "HID access requires the optional hidapi dependency; "
            "install openhidbus[hid]"
        ) from exc


def _requires_process_hidapi(hid_module: HidModule) -> bool:
    # A binding loaded from a file is native code whose calls can block while
    # holding the interpreter lock, so a child process owns its handles.
    return getattr(hid_module, "__file__", None) is not None


def _enumerate(hid_module: HidModule) -> list[Candidate]:
    """Enumerate candidates, in an owner process for a native binding.

    Native HIDAPI then never initializes on a host worker thread; on macOS
    that can crash the host process when it exits.
    """
    if not _requires_process_hidapi(hid_module):
        return enumerate_candidates(hid_module)
    return _enumerate_in_owner(str(getattr(hid_module, "__name__", "hid")))


def _enumerate_in_owner(module_name: str) -> list[Candidate]:
    owner = ProcessHidDevice(module_name)
    try:
        candidates = enumerate_candidates(owner)
    except BaseException as exc:
        try:
            owner.close()
        except BaseException as cleanup:
            _attach(exc, "cleanup_errors", (cleanup,))
        raise
    owner.close()
    return candidates


def discover_selectors() -> tuple[str, ...]:
    """List HID interface candidates without opening them."""
    pool = NativeCallPool()
    try:
        candidates = pool.management.invoke(
            lambda: _enumerate(_load_hid()), _NATIVE_FEATURE_TIMEOUT_S
        )
        return tuple(candidate.selector for candidate in candidates)
    finally:
        pool.close(lambda: None)


def open_session(
    selector: str | None = None,
    *,
    unverified_bus_io: bool = False,
    total_wait_allowance_ms: int = DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
    _discovery_deadline: float | None = None,
) -> HidSession:
    """Open read-only or explicitly allow unverified bus I/O."""
    validate_total_wait_allowance(total_wait_allowance_ms)
    if not isinstance(unverified_bus_io, bool):
        raise ValueError("unverified_bus_io must be a boolean")
    if unverified_bus_io:
        HidSession._boottime()
    deadline = _new_discovery_deadline() if _discovery_deadline is None else _discovery_deadline
    _check_discovery_deadline(deadline)
    hid_module = _load_hid()
    _check_discovery_deadline(deadline)
    native_pool = NativeCallPool()
    try:
        candidates = native_pool.management.invoke(
            lambda: _enumerate(hid_module),
            _DISCOVERY_TIMEOUT_S,
            remaining=lambda: deadline - monotonic(),
        )
        candidate = select_candidate(candidates, selector)
        return _open_candidate(
        hid_module, candidate, deadline,
        bus_io=unverified_bus_io, unverified_bus_io=unverified_bus_io,
        total_wait_allowance_ms=total_wait_allowance_ms,
        retain_discovery_deadline=_discovery_deadline is not None,
            native_pool=native_pool,
        )
    except BaseException as exc:
        native_pool.close(lambda: None)
        raise exc


def _open_candidate_path(
    pool: NativeCallPool,
    path: bytes,
    device: HidDevice,
    remaining: Callable[[], float],
) -> None:
    try:
        pool.management.invoke(
            lambda: device.open_path(path), _DISCOVERY_TIMEOUT_S, remaining=remaining
        )
    except OSError as exc:
        message = "failed to open HID interface"
        if sys.platform == "linux":
            message += "; verify access to the selected /dev/hidraw* node"
        raise TransportError(message) from exc


def _open_diagnostic_handle(
    pool: NativeCallPool,
    path: bytes,
    new_device: Callable[[], ProcessHidDevice],
    remaining: Callable[[], float],
) -> ProcessHidDevice | None:
    """Open a second owner on the same path, or return None if the OS refuses it."""
    try:
        device = pool.management.invoke(new_device, _DISCOVERY_TIMEOUT_S, remaining=remaining)
    except OSError:
        return None
    try:
        pool.diagnostic.invoke(
            lambda: device.open_path(path), _DISCOVERY_TIMEOUT_S, remaining=remaining
        )
    except OSError:
        pool.diagnostic.invoke(
            lambda: _close_devices((device,)), _DISCOVERY_TIMEOUT_S, remaining=remaining
        )
        return None
    except BaseException as exc:
        try:
            _close_devices((device,))
        except BaseException as cleanup:
            _attach(exc, "cleanup_errors", (cleanup,))
        raise
    return device


def _idle_diagnostic_reader(device: ProcessHidDevice) -> Callable[[int], bytes]:
    def read_diagnostic_feature(report_id: int) -> bytes:
        return read_feature_report_from(device.get_feature_report_if_idle, report_id)

    return read_diagnostic_feature


def _open_candidate(
    hid_module: HidModule,
    candidate: Candidate,
    deadline: float,
    *,
    bus_io: bool = False,
    unverified_bus_io: bool = False,
    total_wait_allowance_ms: int = DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
    retain_discovery_deadline: bool = False,
    native_pool: NativeCallPool | None = None,
) -> HidSession:
    _check_discovery_deadline(deadline)
    pool = native_pool or NativeCallPool()
    device: HidDevice | None = None
    process_device: ProcessHidDevice | None = None
    diagnostic_device: HidDevice | None = None
    process_hidapi = _requires_process_hidapi(hid_module)
    module_name = str(getattr(hid_module, "__name__", "hid"))

    def new_process_device() -> ProcessHidDevice:
        return ProcessHidDevice(module_name)

    def close_opened() -> None:
        devices = tuple(
            opened for opened in (device, diagnostic_device) if opened is not None
        )
        _close_devices(devices)

    def remaining() -> float:
        return deadline - monotonic()

    try:
        try:
            if process_hidapi:
                process_device = pool.management.invoke(
                    new_process_device, _DISCOVERY_TIMEOUT_S, remaining=remaining
                )
                device = process_device
            else:
                device = pool.management.invoke(
                    hid_module.device, _DISCOVERY_TIMEOUT_S, remaining=remaining
                )
        except OSError as exc:
            raise TransportError("failed to create HID device") from exc
        _open_candidate_path(pool, candidate.path, device, remaining)
        diagnostic_feature_reader: Callable[[int], bytes] | None = None
        if process_device is not None:
            # Some OS/HIDAPI combinations allow only one open handle per path;
            # diagnostics then read only while the main owner is idle.
            diagnostic_device = _open_diagnostic_handle(
                pool, candidate.path, new_process_device, remaining
            )
            if diagnostic_device is None:
                diagnostic_feature_reader = _idle_diagnostic_reader(process_device)
        identity = _identify_opened(
            pool, device, deadline, bus_io=bus_io
        )
    except BaseException as exc:
        if device is not None:
            pool.close(close_opened)
        else:
            pool.close(lambda: None)
        try:
            pool.wait_closed(max(0.0, deadline - monotonic()))
        except BaseException as cleanup:
            _attach(exc, "cleanup_errors", (cleanup,))
        raise
    assert device is not None
    try:
        return HidSession(
            device,
            identity,
            candidate.path,
            bus_io=bus_io,
            unverified_bus_io=unverified_bus_io,
            total_wait_allowance_ms=total_wait_allowance_ms,
            discovery_deadline=deadline if retain_discovery_deadline else None,
            native_pool=pool,
            diagnostic_device=diagnostic_device,
            diagnostic_feature_reader=diagnostic_feature_reader,
        )
    except BaseException:
        pool.close(close_opened)
        raise


def _identify_opened(
    pool: NativeCallPool,
    device: HidDevice,
    deadline: float,
    *,
    bus_io: bool,
) -> DeviceIdentity:
    """Admit the opened interface and read its validated Device Identity."""

    def remaining() -> float:
        return deadline - monotonic()

    _check_discovery_deadline(deadline)
    declarations = None
    if bus_io:
        raw = pool.management.invoke(
            lambda: read_report_descriptor(device),
            _DISCOVERY_TIMEOUT_S,
            remaining=remaining,
        )
        declarations = read_report_declarations(raw)
    identity = _discover(pool, device, deadline, check_ready=not bus_io)
    if declarations is not None:
        validate_report_declarations(declarations, identity)
    _check_discovery_deadline(deadline)
    return identity


def _discover(
    pool: NativeCallPool,
    device: HidDevice,
    deadline: float,
    *,
    check_ready: bool = True,
) -> DeviceIdentity:
    def remaining() -> float:
        return deadline - monotonic()

    _check_discovery_deadline(deadline)
    identity = DeviceIdentity.from_report(
        pool.management.invoke(
            lambda: read_feature_report(device, 0x01),
            _DISCOVERY_TIMEOUT_S,
            remaining=remaining,
        )
    )
    _check_discovery_deadline(deadline)
    if check_ready:
        _validate_reset_ready(
            pool.management.invoke(
                lambda: read_feature_report(device, 0x02),
                _DISCOVERY_TIMEOUT_S,
                remaining=remaining,
            )
        )
        _check_discovery_deadline(deadline)
    return identity
