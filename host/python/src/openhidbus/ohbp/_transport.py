# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
# Copyright (c) 2027 Ji Dong

"""Private OHBP HID I/O, connection lifecycle and channel transaction management."""

from __future__ import annotations

import logging
import os
import queue
import sys
import time
from asyncio import CancelledError as AsyncCancelledError
from collections.abc import Callable, Iterator
from concurrent.futures import CancelledError, Future
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import TIMEOUT_MAX, BoundedSemaphore, Condition, Event, Lock, RLock, Thread
from time import monotonic
from typing import Generic, NoReturn, Protocol, TypeVar, cast

from openhidbus.errors import (
    CompletionUnknownError,
    DeviceError,
    DiscoveryDeadlineExpired,
    InvalidFeatureReportError,
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
    _attach,
    _cleanup_preserving_error,
    _evidence,
)
from openhidbus.hid_transport import _HidDevice as HidDevice
from openhidbus.ohbp._adapter import (
    DeviceIdentity,
    SystemStatus,
    _validate_reset_ready,
    channel_reset_pending,
)
from openhidbus.ohbp._frame import ResponseReassembler, fragment_message, normalize_report
from openhidbus.ohbp._stream import (
    StreamHeader,
    control_execution_failed,
    control_rejected_before_execution,
)
from openhidbus.ohbp.descriptor import read_report_declarations, validate_report_declarations

_Result = TypeVar("_Result")
_STOP = object()
_deadline_capacity = BoundedSemaphore(4)
_logger = logging.getLogger(__name__)


class DeadlineOperation(Generic[_Result]):
    """Return by a deadline while retaining and disposing an unclaimed result."""

    def __init__(
        self,
        deadline: float,
        action: Callable[[], _Result],
        discard: Callable[[_Result], None],
        timeout_error: Callable[[Future[None]], BaseException],
        *,
        name: str,
        on_finish: Callable[[], None] = lambda: None,
        ignore_late_error: Callable[[BaseException], bool] = lambda _: False,
    ) -> None:
        self._deadline = deadline
        self._action = action
        self._discard = discard
        self._timeout_error = timeout_error
        self._name = name
        self._on_finish = on_finish
        self._ignore_late_error = ignore_late_error
        self._condition = Condition()
        self._finished = False
        self._abandoned = False
        self._claimed = False
        self._result: _Result | None = None
        self._error: BaseException | None = None
        self.completion: Future[None] = Future()
        self.completion.set_running_or_notify_cancel()

    def wait(self) -> _Result:
        if not _deadline_capacity.acquire(blocking=False):
            self._on_finish()
            raise TransportError("HID discovery worker capacity is exhausted")
        try:
            Thread(target=self._run, name=self._name, daemon=True).start()
        except BaseException:
            _deadline_capacity.release()
            self._on_finish()
            raise
        try:
            with self._condition:
                while not self._finished and not self._abandoned:
                    remaining = self._deadline - monotonic()
                    if remaining <= 0:
                        self._abandoned = True
                        break
                    self._condition.wait(min(remaining, TIMEOUT_MAX))
                if self._finished:
                    self._claimed = True
                    self._condition.notify_all()
                    if self._error is not None:
                        raise self._error
                    return cast(_Result, self._result)
                raise self._timeout_error(self.completion)
        except BaseException:
            with self._condition:
                if not self._claimed:
                    self._abandoned = True
                    self._condition.notify_all()
            raise

    def _run(self) -> None:
        result: _Result | None = None
        error: BaseException | None = None
        try:
            result = self._action()
        except BaseException as exc:
            error = exc
        with self._condition:
            publish = not self._abandoned and monotonic() < self._deadline
            if publish:
                self._result = result
                self._error = error
                self._finished = True
                self._condition.notify_all()
                while not self._claimed and not self._abandoned:
                    self._condition.wait()
                publish = self._claimed
            else:
                self._abandoned = True
                self._condition.notify_all()
        if not publish:
            try:
                if error is None:
                    self._discard(cast(_Result, result))
                elif not self._ignore_late_error(error):
                    raise error
            except BaseException as exc:
                error = exc
            else:
                error = None
        self._on_finish()
        _deadline_capacity.release()
        if not publish and error is not None:
            _logger.error("Late %s or cleanup failed (%s)", self._name, type(error).__name__)
            self.completion.set_exception(error)
        else:
            self.completion.set_result(None)


class NativeWorkerBusyError(TransportError):
    """A native role is retained by an earlier call that outlived its wait."""


@dataclass
class _Call(Generic[_Result]):
    action: Callable[[], _Result]
    completed: Event
    result: _Result | None = None
    error: BaseException | None = None
    abandoned: bool = False


class NativeCallWorker:
    """One reserved worker that never queues behind a call that timed out."""

    def __init__(self, name: str) -> None:
        self._name = name
        self._calls: queue.Queue[_Call[object] | object] = queue.Queue(maxsize=2)
        self._lock = Lock()
        self._closed = False
        self._busy = False
        self._late_error: BaseException | None = None
        self._idle = Event()
        self._idle.set()
        self._thread = Thread(target=self._run, name=name, daemon=True)
        self._thread.start()

    def invoke(
        self,
        action: Callable[[], _Result],
        timeout: float,
        *,
        remaining: Callable[[], float] | None = None,
    ) -> _Result:
        if (remaining() if remaining is not None else timeout) <= 0:
            raise TimeoutError(f"{self._name} call expired before submission")
        call: _Call[_Result] = _Call(action, Event())
        deadline = monotonic() + timeout
        with self._lock:
            if self._closed:
                raise TransportError(f"{self._name} worker is closed")
            if self._busy:
                raise NativeWorkerBusyError(
                    f"an earlier {self._name} call is still blocked; the HID handle is retained"
                )
            self._busy = True
            self._idle.clear()
        self._calls.put_nowait(call)
        while not call.completed.is_set():
            wait = remaining() if remaining is not None else deadline - monotonic()
            if wait <= 0:
                with self._lock:
                    call.abandoned = True
                    if (
                        call.completed.is_set()
                        and call.error is not None
                        and self._late_error is None
                    ):
                        self._late_error = call.error
                raise TimeoutError(
                    f"{self._name} call exceeded its deadline; the call and HID handle are retained"
                )
            call.completed.wait(min(0.1, wait))
        if call.error is not None:
            raise call.error
        return cast(_Result, call.result)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._calls.put_nowait(_STOP)

    def wait_idle(self, timeout: float | None) -> bool:
        return self._idle.wait(timeout)

    @property
    def late_errors(self) -> tuple[BaseException, ...]:
        with self._lock:
            return () if self._late_error is None else (self._late_error,)

    def _run(self) -> None:
        while True:
            item = self._calls.get()
            if item is _STOP:
                return
            call = cast(_Call[object], item)
            try:
                call.result = call.action()
            except BaseException as exc:
                call.error = exc
            finally:
                with self._lock:
                    if call.abandoned and call.error is not None and self._late_error is None:
                        self._late_error = call.error
                    self._busy = False
                    self._idle.set()
                    call.completed.set()


class NativeCallPool:
    """Independent native-capacity for Output, Input and Feature operations."""

    def __init__(self) -> None:
        self.output = NativeCallWorker("openhidbus-hid-output")
        self.input = NativeCallWorker("openhidbus-hid-input")
        self.management = NativeCallWorker("openhidbus-hid-management")
        self.diagnostic = NativeCallWorker("openhidbus-hid-diagnostic")
        self._closed = False
        self._cleanup_started = False
        self._cleanup_action: Callable[[], None] | None = None
        self._cleanup_done = Event()
        self._cleanup_error: BaseException | None = None
        self._lock = Lock()

    def close(self, cleanup: Callable[[], None]) -> None:
        with self._lock:
            if self._cleanup_action is not None:
                return
            self._cleanup_action = cleanup
            self._closed = True
        self.output.close()
        self.input.close()
        self.management.close()
        self.diagnostic.close()

    @property
    def cleanup_complete(self) -> bool:
        return self._cleanup_done.is_set()

    def wait_closed(self, timeout: float | None) -> bool:
        if self._cleanup_done.is_set():
            self._raise_cleanup_error()
            return True
        deadline = None if timeout is None else monotonic() + timeout
        if not self.output.wait_idle(timeout):
            return False
        left = None if deadline is None else max(0.0, deadline - monotonic())
        if not self.input.wait_idle(left):
            return False
        left = None if deadline is None else max(0.0, deadline - monotonic())
        if not self.management.wait_idle(left):
            return False
        left = None if deadline is None else max(0.0, deadline - monotonic())
        if not self.diagnostic.wait_idle(left):
            return False
        with self._lock:
            if not self._cleanup_started:
                action = self._cleanup_action
                if action is None:
                    raise TransportError("native call pool has not been closed")
                self._cleanup_started = True
                Thread(
                    target=self._cleanup,
                    args=(action,),
                    name="openhidbus-hid-cleanup",
                    daemon=True,
                ).start()
        left = None if deadline is None else max(0.0, deadline - monotonic())
        completed = self._cleanup_done.wait(left)
        if completed and self._cleanup_error is not None:
            self._raise_cleanup_error()
        return completed

    def _raise_cleanup_error(self) -> None:
        if self._cleanup_error is not None:
            raise self._cleanup_error

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    @property
    def late_errors(self) -> tuple[BaseException, ...]:
        return (
            *self.output.late_errors,
            *self.input.late_errors,
            *self.management.late_errors,
            *self.diagnostic.late_errors,
        )

    def _cleanup(self, cleanup: Callable[[], None]) -> None:
        try:
            self.output.wait_idle(None)
            self.input.wait_idle(None)
            self.management.wait_idle(None)
            cleanup()
        except BaseException as exc:
            self._cleanup_error = exc
        finally:
            self._cleanup_done.set()


_REPORT_SIZE = 64


def read_feature_report(device: HidDevice, report_id: int) -> bytes:
    try:
        raw = bytes(device.get_feature_report(report_id, _REPORT_SIZE))
    except TransportError:
        raise
    except OSError as exc:
        raise TransportError(f"failed to read HID Feature report 0x{report_id:02x}") from exc
    try:
        return normalize_report(raw, report_id)
    except (TransportError, ValueError) as exc:
        raise InvalidFeatureReportError(f"invalid HID Feature report 0x{report_id:02x}") from exc


def read_report_descriptor(device: HidDevice) -> bytes:
    try:
        return bytes(device.get_report_descriptor())
    except TransportError:
        raise
    except AttributeError as exc:
        raise TransportError(
            "HID backend cannot read the report descriptor; hidapi 0.15 or later is required"
        ) from exc
    except (OSError, ValueError, TypeError) as exc:
        raise TransportError("failed to read the HID report descriptor") from exc


DEFAULT_TOTAL_WAIT_ALLOWANCE_MS = 31_000


_READ_SLICE_MS = 20


_INFO_VERIFICATION_S = 5.0


_Snapshot = TypeVar("_Snapshot")


class _Request(Protocol):
    def encode(self) -> bytes: ...

    def parse_response(self, message: bytes) -> object: ...


@dataclass(frozen=True)
class ChannelResetAuthorization:
    """Evidence required before a channel reset can be submitted."""

    synchronized_history: bool
    board_reset_safe: bool
    clock_was_set: bool


@dataclass(frozen=True)
class ChannelResetResult:
    """A successful channel-reset result with its required INFO snapshot."""

    status: int
    channel_info: object


class ChannelLifetime:
    def __init__(self) -> None:
        self._condition = Condition()
        self._closed = False
        self._active = 0

    @contextmanager
    def operation(self) -> Iterator[None]:
        with self._condition:
            if self._closed:
                raise ValueError("channel handle is closed")
            self._active += 1
        try:
            yield
        finally:
            with self._condition:
                self._active -= 1
                self._condition.notify_all()

    def close(self) -> None:
        with self._condition:
            self._closed = True
            while self._active:
                self._condition.wait()


@dataclass
class _Pending:
    request: _Request
    header: StreamHeader
    response: ResponseReassembler
    previous_sequence: int
    previous_failed: bool
    previous_recovery_status: int


@dataclass
class _ExchangeWaiter:
    event: Event = field(default_factory=Event)
    result: object | None = None
    error: CompletionUnknownError | None = None
    deadline: float | None = None
    output_started: bool = False
    write_error: Exception | None = None
    end_handed_off: bool = False
    end_invoked: bool = False
    end_completed: bool = False
    input_during_write: bool = False
    provisional: bool = False
    overlapping_read: int | None = None


def _require_recovered(status: int) -> None:
    if status == 0x15:
        raise UnsupportedOperationError("channel outcome is unknown; recovery is required")
    if status == 0x0A:
        raise UnsupportedOperationError("channel was inhibited; recovery is required")


@dataclass
class _RequestState:
    last_sequence: int
    pending: _Pending | None = None
    failed: bool = False
    info_check_pending: bool = False
    info_result: object | None = None
    failure_generation: int = 0
    recovery_status: int = 0


def validate_total_wait_allowance(value: int) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or not 1_001 <= value <= 0xFFFF_FFFF:
        raise ValueError("total_wait_allowance_ms must be an integer from 1001 to 4294967295")


def _require_output_safety(ordering: bool, clean_boundary: bool) -> None:
    if not ordering:
        raise UnsupportedOperationError(
            "HID backend cannot order Input with actual Output initiation; "
            "channel I/O is unavailable"
        )
    if not clean_boundary:
        raise UnsupportedOperationError(
            "HID backend cannot establish a clean host-traffic boundary; channel I/O is unavailable"
        )


class HidChannels:
    """Generic shared Input/Output dispatcher for one direct HID backend."""

    def __init__(
        self,
        backend: HidTransport,
        *,
        supports_output_input_initiation_ordering: bool = False,
        supports_clean_traffic_boundary: bool = False,
        total_wait_allowance_ms: int = DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
    ) -> None:
        validate_total_wait_allowance(total_wait_allowance_ms)
        self._transport = backend
        self._supports_output_input_initiation_ordering = supports_output_input_initiation_ordering
        self._supports_clean_traffic_boundary = supports_clean_traffic_boundary
        self._total_wait_allowance_ms = total_wait_allowance_ms
        self._request_lock = Lock()
        self._unbound_info_locks: dict[int, RLock] = {}
        self._write_lock = Lock()
        self._read_lock = Lock()
        self._waiters_lock = Lock()
        # Signalled whenever _active_read clears or an END handoff finishes, so
        # END handoffs never overlap a read and new reads wait for handoffs.
        self._read_idle = Condition(self._waiters_lock)
        self._handoff_pending = 0
        self._registration_lock = Lock()
        self._waiters: dict[int, _ExchangeWaiter] = {}
        self._info_checks: dict[int, Callable[[], object]] = {}
        self._info_verifications: dict[int, float] = {}
        self._initial_info_deadlines: dict[int, float] = {}
        self._channels: dict[int, HidChannel] = {}
        self._advertised_ids = frozenset(
            data_id
            for ids in (backend.identity.i2c_report_ids(), backend.identity.spi_report_ids())
            for _, data_id in ids
        )
        self._unresolved_delivery: set[int] = set()
        self._unresolved_waiters: dict[int, _ExchangeWaiter] = {}
        self._unresolved_channel_recovery: set[int] = set()
        self._active_read: int | None = None
        self._held_input: tuple[bytes, int] | None = None
        self._read_number = 0
        self._closed = False
        self._session_failed = False
        self._identity_changed = False
        self._active_channel_operations = 0
        self._reset_barrier = False
        self._session_failure_notified = False

    def channel(self, report_id: int, max_message_size: int, operation_ms: int) -> HidChannel:
        """Return the shared generic state for one data report ID."""
        with self._registration_lock:
            previous = self._channels.get(report_id)
            if previous is not None:
                previous._validate_limits(max_message_size, operation_ms)
                return previous
            lock = self._unbound_info_locks.pop(report_id, None)
            if lock is None:
                lock = RLock()
            channel = HidChannel(
                self,
                report_id,
                max_message_size,
                operation_ms,
                lock,
            )
            with self._waiters_lock:
                with self._request_lock:
                    self._channels[report_id] = channel
                if self._session_failed:
                    self._request_fail_channel(report_id)
            return channel

    def existing_channel(self, report_id: int) -> HidChannel | None:
        with self._registration_lock:
            return self._channels.get(report_id)

    @contextmanager
    def info_operation(self, report_id: int) -> Iterator[None]:
        """Order a channel INFO observation with its bus operations."""
        with self._registration_lock:
            channel = self._channels.get(report_id)
            if channel is not None:
                lock = channel._lock
            else:
                unbound_lock = self._unbound_info_locks.get(report_id)
                if unbound_lock is None:
                    unbound_lock = RLock()
                    self._unbound_info_locks[report_id] = unbound_lock
                lock = unbound_lock
        with lock:
            yield

    def exchange(
        self,
        report_id: int,
        operation_ms: int,
        make_request: Callable[[int], _Request],
        verify_info: Callable[[object], None] | None = None,
        *,
        recovery_reset: bool = False,
    ) -> object:
        waiter = _ExchangeWaiter()
        request_not_submitted = False
        with self._waiters_lock:
            self._check_admission_locked(report_id, recovery_reset)
            _require_output_safety(
                self._supports_output_input_initiation_ordering,
                self._supports_clean_traffic_boundary,
            )
            frames = self._request_start(report_id, make_request, recovery_reset=recovery_reset)
            self._info_checks.pop(report_id, None)
            self._initial_info_deadlines.pop(report_id, None)
            if verify_info is not None:
                self._info_checks[report_id] = lambda: verify_info(
                    self._request_info_result(report_id)
                )
            self._waiters[report_id] = waiter
        try:
            try:
                deadline = self._write_frames(report_id, waiter, frames, operation_ms)
            except CancelledError:
                raise
            except Exception as exc:
                with self._waiters_lock:
                    if not waiter.output_started and not waiter.event.is_set():
                        self._request_cancel_unsubmitted(report_id)
                        self._info_checks.pop(report_id, None)
                        request_not_submitted = True
                        _attach(exc, "request_not_submitted", True)
                        raise
                    self._unresolved_delivery.add(report_id)
                    waiter.write_error = exc
                self._reconcile_write_failure(report_id, waiter, exc)

            return self._await_response(report_id, waiter, deadline)
        except BaseException as exc:
            if (
                waiter.error is not None
                and exc is not waiter.error
                and not isinstance(exc, CompletionUnknownError)
            ):
                raise waiter.error from exc
            if request_not_submitted:
                raise
            if isinstance(exc, CancelledError) or not isinstance(exc, Exception):
                self._settle_interruption(report_id, waiter, exc)
                raise
            if isinstance(exc, CompletionUnknownError):
                raise
            error = self._completion_unknown(
                "HID request failed; completion is unknown",
                (report_id,),
                exc,
            )
            self._fail_channel(report_id, error)
            raise error from exc
        finally:
            with self._waiters_lock:
                if self._waiters.get(report_id) is waiter:
                    del self._waiters[report_id]

    def _check_admission_locked(self, report_id: int, recovery_reset: bool) -> None:
        if self._closed:
            raise TransportError("HID session is closed")
        if self._reset_barrier:
            raise TransportError("adapter reset barrier is active")
        if self._session_failed:
            raise TransportError("channel status must be checked after a transport failure")
        if report_id in self._unresolved_delivery:
            raise TransportError("response delivery is unresolved; channel cannot be reused")
        if recovery_reset:
            return
        _require_recovered(self._request_recovery_status(report_id))
        if report_id in self._unresolved_channel_recovery:
            raise TransportError("channel recovery is unresolved; channel cannot be reused")

    def _write_frames(
        self,
        report_id: int,
        waiter: _ExchangeWaiter,
        frames: tuple[bytes, ...],
        operation_ms: int,
    ) -> float:
        """Hand off the single Output frame and return the request's total-wait deadline."""
        self._require_single_output(frames)
        frame = frames[0]
        with self._write_lock:
            total_wait = (operation_ms + self._total_wait_allowance_ms) / 1000
            deadline = self._transport._boottime() + total_wait
            with self._waiters_lock:
                waiter.deadline = deadline
            with self._waiters_lock:
                self._await_read_idle_locked(deadline)
                if waiter.event.is_set():
                    return deadline
                waiter.output_started = True
                waiter.end_handed_off = True
                waiter.overlapping_read = self._active_read
            self._submit_frame(report_id, waiter, frame, deadline)
            with self._waiters_lock:
                completed_at = self._transport._boottime()
                waiter.end_completed = True
                if not waiter.event.is_set():
                    if completed_at >= deadline:
                        if waiter.input_during_write:
                            self._unresolved_delivery.add(report_id)
                        cause = TimeoutError("HID response total-wait limit expired")
                        self._fail_channel_locked(
                            report_id,
                            self._completion_unknown(
                                "HID response timed out; completion is unknown",
                                (report_id,),
                                cause,
                            ),
                        )
                    elif waiter.provisional:
                        self._commit_response_locked(report_id, waiter, completed_at)
        return deadline

    @staticmethod
    def _require_single_output(frames: tuple[bytes, ...]) -> None:
        if len(frames) != 1:
            raise UnsupportedOperationError(
                "HID backend does not support fragmented Output requests"
            )

    def _submit_frame(
        self,
        report_id: int,
        waiter: _ExchangeWaiter,
        frame: bytes,
        deadline: float,
    ) -> None:
        def mark_started() -> None:
            self._mark_end_invoked(report_id, waiter)

        written = self._transport._write_report_with_deadline(
            frame,
            deadline,
            on_start=mark_started,
        )
        if written != len(frame):
            raise OSError("short HID Output write")

    def _mark_end_invoked(self, report_id: int, waiter: _ExchangeWaiter) -> None:
        """Record that the native worker has begun this END submission."""
        with self._waiters_lock:
            if self._waiters.get(report_id) is waiter:
                waiter.end_invoked = True

    def _reconcile_write_failure(
        self, report_id: int, waiter: _ExchangeWaiter, exc: Exception
    ) -> NoReturn:
        """Wait for any response to a failed write, then raise its outcome."""
        if not waiter.output_started or waiter.deadline is None:
            self._fail_session(exc)
            raise exc
        reconciliation_error: Exception | None = None
        try:
            self._await_response(report_id, waiter, waiter.deadline)
        except CancelledError:
            raise
        except Exception as failure:
            reconciliation_error = waiter.error or failure
        with self._waiters_lock:
            if not self._closed:
                self._unresolved_waiters[report_id] = waiter
            if self._closed and waiter.error is not None:
                raise waiter.error from exc
        affected = (
            None
            if reconciliation_error is None
            else _evidence(reconciliation_error, "affected_report_ids")
        )
        if affected is None:
            affected = (report_id,)
        error = self._completion_unknown("HID write failed; completion is unknown", affected, exc)
        if reconciliation_error is not None:
            _attach(error, "completion_error", reconciliation_error)
        raise error from exc

    def _settle_interruption(
        self, report_id: int, waiter: _ExchangeWaiter, exc: BaseException
    ) -> None:
        """Attach outcome evidence to an interruption and fence unresolved work."""
        if waiter.write_error is not None:
            _attach(exc, "write_error", waiter.write_error)
        if waiter.output_started and waiter.deadline is not None:
            self._await_interrupted_response(report_id, waiter, waiter.deadline, exc)
        with self._waiters_lock:
            if not waiter.output_started and not waiter.event.is_set():
                self._request_cancel_unsubmitted(report_id)
                _attach(exc, "request_not_submitted", True)
            elif waiter.event.is_set() and waiter.error is None:
                _attach(exc, "request_result", waiter.result)
            elif waiter.error is not None:
                self._unresolved_delivery.add(report_id)
                if not self._closed:
                    self._unresolved_waiters[report_id] = waiter
                _attach(exc, "completion_error", waiter.error)
            elif not waiter.event.is_set():
                self._unresolved_delivery.add(report_id)
                if not self._closed:
                    self._unresolved_waiters[report_id] = waiter
                self._fail_channel_locked(
                    report_id,
                    self._completion_unknown(
                        "HID request interrupted; completion is unknown",
                        (report_id,),
                        TransportError("request was interrupted"),
                    ),
                )

    def _await_interrupted_response(
        self,
        report_id: int,
        waiter: _ExchangeWaiter,
        deadline: float,
        exc: BaseException,
    ) -> None:
        """Keep waiting through further interruptions until the response deadline."""
        while not waiter.event.is_set():
            try:
                self._await_response(report_id, waiter, deadline)
            except (KeyboardInterrupt, SystemExit, CancelledError, AsyncCancelledError):
                continue
            except Exception as failure:
                _attach(exc, "completion_error", failure)
                return
            else:
                return

    def _await_read_idle_locked(self, deadline: float) -> None:
        """Wait, until the deadline, for any in-progress read to finish.

        Input from a read that overlaps the END handoff cannot be attributed
        to the request, so the handoff waits for a read boundary. If the wait
        expires, the overlap check in _dispatch_input still applies.
        """
        self._handoff_pending += 1
        try:
            while self._active_read is not None:
                remaining = deadline - self._transport._boottime()
                if remaining <= 0:
                    return
                self._read_idle.wait(min(remaining, _READ_SLICE_MS / 1000))
        finally:
            self._handoff_pending -= 1
            if not self._handoff_pending:
                self._read_idle.notify_all()

    def _await_response(self, report_id: int, waiter: _ExchangeWaiter, deadline: float) -> object:
        while not waiter.event.is_set():
            remaining = deadline - self._transport._boottime()
            if remaining <= 0:
                return self._expire_response(report_id, waiter)
            try:
                acquired_immediately = self._read_lock.acquire(blocking=False)
                if not acquired_immediately and not self._read_lock.acquire(
                    timeout=min(remaining, _READ_SLICE_MS / 1000)
                ):
                    continue
                try:
                    if waiter.event.is_set():
                        continue
                    if not acquired_immediately:
                        remaining = deadline - self._transport._boottime()
                        if remaining <= 0:
                            continue
                    if self._held_input is None:
                        self._read_slice(remaining, deadline)
                    if self._held_input is not None:
                        raw, read_number = self._held_input
                        observed_at = self._transport._boottime()
                        self._held_input = None
                        self._dispatch_input(raw, read_number, observed_at)
                        self.notify_session_failure()
                finally:
                    self._read_lock.release()
            except CancelledError:
                raise
            except Exception as exc:
                self._fail_session(exc)
                raise
        if waiter.error is not None:
            raise waiter.error
        return waiter.result

    def _expire_response(self, report_id: int, waiter: _ExchangeWaiter) -> object:
        """Fail an expired exchange unless a concurrent outcome already settled it."""
        cause = TimeoutError("HID response total-wait limit expired")
        error = self._completion_unknown(
            "HID response timed out; completion is unknown",
            (report_id,),
            cause,
        )
        if not self._timeout_channel(report_id, waiter, error):
            if waiter.error is not None:
                raise waiter.error
            if waiter.event.is_set():
                return waiter.result
        raise error from cause

    def _read_slice(self, remaining: float, deadline: float) -> None:
        """Perform one bounded Input read; the caller holds the read lock."""
        with self._waiters_lock:
            while self._handoff_pending:
                wait_s = deadline - self._transport._boottime()
                if wait_s <= 0:
                    break
                self._read_idle.wait(min(wait_s, _READ_SLICE_MS / 1000))
            self._read_number += 1
            read_number = self._read_number
            self._active_read = read_number
        try:
            timeout_ms = min(_READ_SLICE_MS, max(1, int(remaining * 1000)))
            raw = self._transport._read_report_with_deadline(64, timeout_ms, deadline)
            if raw:
                self._held_input = (bytes(raw), read_number)
        finally:
            with self._waiters_lock:
                if self._active_read == read_number and self._held_input is None:
                    self._active_read = None
                    self._read_idle.notify_all()

    def _dispatch_input(
        self,
        report: bytes,
        read_number: int | None = None,
        observed_at: float | None = None,
    ) -> None:
        with self._waiters_lock:
            if self._active_read == read_number:
                self._active_read = None
                self._read_idle.notify_all()
            if not report:
                self._fail_session_locked(TransportError("HID Input report has no ID"))
                return
            report_id = report[0]
            if report_id not in self._channels:
                if report_id in self._advertised_ids:
                    self._unresolved_delivery.add(report_id)
                else:
                    self._fail_session_locked(
                        TransportError("HID Input report has no identifiable channel")
                    )
                return
            try:
                waiter = self._waiters.get(report_id)
                if waiter is not None and not waiter.event.is_set():
                    if observed_at is not None and self._expire_waiter_locked(
                        report_id, waiter, observed_at
                    ):
                        return
                    self._admit_input_locked(report_id, waiter, read_number)
                result = self._request_feed(report)
                if result is not None:
                    self._complete_waiter_locked(*result, observed_at)
            except TransportError as exc:
                error = (
                    exc
                    if isinstance(exc, CompletionUnknownError)
                    else self._completion_unknown(
                        "HID response failed; completion is unknown",
                        (report_id,),
                        exc,
                    )
                )
                error.affected_report_ids = (report_id,)
                self._fail_channel_locked(report_id, error)

    def _admit_input_locked(
        self, report_id: int, waiter: _ExchangeWaiter, read_number: int | None
    ) -> None:
        if read_number is not None and waiter.overlapping_read == read_number:
            self._unresolved_delivery.add(report_id)
            raise TransportError("Input observation overlaps END handoff")
        if not waiter.end_handed_off:
            self._unresolved_delivery.add(report_id)
            raise TransportError("Input arrived before END handoff")
        if not waiter.end_invoked:
            self._unresolved_delivery.add(report_id)
            raise TransportError("Input arrived before END native invocation")
        if not waiter.end_completed:
            waiter.input_during_write = True

    def _complete_waiter_locked(
        self, report_id: int, response: object, observed_at: float | None
    ) -> None:
        waiter = self._waiters.get(report_id)
        if waiter is None or waiter.event.is_set():
            return
        commit_at = None
        if observed_at is not None or (waiter.end_completed and report_id in self._info_checks):
            commit_at = self._transport._boottime()
            if self._expire_waiter_locked(report_id, waiter, commit_at):
                return
        waiter.result = response
        if waiter.end_completed:
            self._commit_response_locked(report_id, waiter, commit_at)
        else:
            waiter.provisional = True

    def _commit_response_locked(
        self,
        report_id: int,
        waiter: _ExchangeWaiter,
        committed_at: float | None,
    ) -> None:
        if (
            committed_at is not None
            and report_id in self._info_checks
            and self._request_has_pending_info(report_id)
        ):
            self._initial_info_deadlines[report_id] = committed_at + _INFO_VERIFICATION_S
        waiter.event.set()

    def _expire_waiter_locked(
        self, report_id: int, waiter: _ExchangeWaiter, observed_at: float
    ) -> bool:
        if waiter.deadline is None or observed_at < waiter.deadline:
            return False
        if not waiter.end_completed:
            self._unresolved_delivery.add(report_id)
        cause = TimeoutError("HID response total-wait limit expired")
        self._fail_channel_locked(
            report_id,
            self._completion_unknown(
                "HID response timed out; completion is unknown",
                (report_id,),
                cause,
            ),
        )
        return True

    def _fail_channel(self, report_id: int, error: CompletionUnknownError) -> None:
        with self._waiters_lock:
            self._fail_channel_locked(report_id, error)

    def _fail_channel_locked(self, report_id: int, error: CompletionUnknownError) -> None:
        self._request_fail_channel(report_id)
        waiter = self._waiters.get(report_id)
        if waiter is not None and not waiter.event.is_set():
            waiter.error = error
            waiter.event.set()

    def _timeout_channel(
        self,
        report_id: int,
        waiter: _ExchangeWaiter,
        error: CompletionUnknownError,
    ) -> bool:
        with self._waiters_lock:
            if waiter.event.is_set():
                return False
            self._request_fail_channel(report_id)
            waiter.error = error
            waiter.event.set()
            return True

    def _fail_session(self, cause: Exception) -> None:
        with self._waiters_lock:
            self._fail_session_locked(cause)
        self.notify_session_failure()

    def notify_session_failure(self) -> None:
        with self._waiters_lock:
            if self._session_failure_notified or not self._session_failed:
                return
            self._session_failure_notified = True
        self.notify_lifecycle("session_change")

    def _fail_session_locked(self, cause: Exception) -> None:
        self._session_failed = True
        if isinstance(cause, SessionMismatchError):
            self._identity_changed = True
        self._request_fail_all()
        affected = tuple(
            sorted(
                report_id
                for report_id, waiter in self._waiters.items()
                if not waiter.event.is_set()
            )
        )
        observed_at = None
        clock_error = None
        if any(self._waiters[report_id].deadline is not None for report_id in affected):
            try:
                observed_at = self._transport._boottime()
            except UnsupportedOperationError as exc:
                clock_error = exc
        for report_id in affected:
            waiter = self._waiters[report_id]
            if not waiter.end_completed and waiter.output_started:
                self._unresolved_delivery.add(report_id)
            if (
                observed_at is not None
                and waiter.deadline is not None
                and observed_at >= waiter.deadline
            ):
                timeout = TimeoutError("HID response total-wait limit expired")
                timeout.__cause__ = cause
                error = self._completion_unknown(
                    "HID response timed out; completion is unknown",
                    affected,
                    timeout,
                )
            else:
                error = self._completion_unknown(
                    "HID session failed; completion is unknown",
                    affected,
                    cause,
                )
                if clock_error is not None:
                    error.cleanup_errors = (clock_error,)
            waiter.error = error
            waiter.event.set()

    @staticmethod
    def _completion_unknown(
        message: str,
        report_ids: tuple[int, ...],
        cause: Exception,
    ) -> CompletionUnknownError:
        error = CompletionUnknownError(message)
        error.affected_report_ids = report_ids
        error.__cause__ = cause
        return error

    def invalidate(self, report_id: int) -> None:
        error = CompletionUnknownError("channel invalidated; completion is unknown")
        error.affected_report_ids = (report_id,)
        self._fail_channel(report_id, error)

    def invalidate_observed_channel(
        self, report_id: int, *, if_no_pending: bool = False, unresolved_reset: bool = False
    ) -> None:
        """Invalidate a registered channel after a relevant INFO observation."""
        with self._registration_lock, self._waiters_lock:
            if unresolved_reset:
                self._unresolved_channel_recovery.add(report_id)
            if report_id in self._channels:
                if if_no_pending and self._request_has_pending_info(report_id):
                    return
                if self._request_recovery_state(report_id) is not None:
                    return
                error = CompletionUnknownError("channel invalidated; completion is unknown")
                error.affected_report_ids = (report_id,)
                self._fail_channel_locked(report_id, error)

    def close(self) -> None:
        try:
            self.notify_lifecycle("session_close")
        finally:
            with self._waiters_lock:
                if not self._closed:
                    self._closed = True
                    self._fail_session_locked(TransportError("HID session is closed"))
                    self._unresolved_waiters.clear()

    def begin_reset_barrier(self) -> None:
        """Fence channel Output before an explicitly authorized reset."""
        with self._waiters_lock:
            if (
                any(not waiter.event.is_set() for waiter in self._waiters.values())
                or self._active_channel_operations
            ):
                raise TransportError("a channel request is active; adapter reset is refused")
            self._reset_barrier = True
        self.notify_lifecycle("system_reset")
        with self._waiters_lock:
            if not self._closed:
                self._closed = True
                self._fail_session_locked(
                    TransportError("adapter reset requested; channel Output is fenced")
                )

    def notify_lifecycle(self, event: object) -> None:
        callbacks: list[Callable[[object], None]] = []
        with self._waiters_lock:
            for channel in self._channels.values():
                callbacks.extend(channel._lifecycle_callbacks.values())
        errors: list[BaseException] = []
        for callback in callbacks:
            try:
                callback(event)
            except BaseException as exc:
                errors.append(exc)
        if errors:
            if len(errors) > 1:
                _attach(errors[0], "cleanup_errors", tuple(errors[1:]))
            raise errors[0]

    def recover(self, report_id: int, read_status: Callable[[], None], observed: int) -> int:
        with self._waiters_lock:
            if self._closed:
                raise TransportError("HID session is closed")
            if self._identity_changed:
                raise SessionMismatchError("session changed; rediscovery is required")
            if report_id in self._unresolved_delivery:
                raise TransportError("response delivery is unresolved; channel cannot be reused")
            _require_recovered(self._request_recovery_status(report_id))
            if report_id in self._unresolved_channel_recovery:
                raise TransportError("channel recovery is unresolved; channel cannot be reused")
            state = self._request_recovery_state(report_id)
            generation = self._request_generation(report_id)
            if state is None and generation == observed:
                return generation
            info_pending = state[1] if state is not None else False
            verify = self._info_checks.get(report_id)
            if info_pending:
                self._initial_info_deadlines.pop(report_id, None)
        try:
            read_status()
            if info_pending:
                if verify is None:
                    raise TransportError("post-command INFO check cannot be verified")
                if self._verify_info(report_id, verify) is not None:
                    raise ValueError("INFO verifier must return None or raise on failure")
        except SessionMismatchError as exc:
            self._fail_session(exc)
            raise
        with self._waiters_lock:
            if state is not None:
                self._request_recover(report_id, generation, info_pending)
                self._info_checks.pop(report_id, None)
                self._session_failed = False
            else:
                self._request_validate_generation(report_id, generation)
            return generation

    def confirm_info(self, report_id: int, verify: Callable[[], object]) -> None:
        with self._waiters_lock:
            self._info_checks[report_id] = verify
        try:
            self._request_confirm_info(report_id, lambda: self._verify_info(report_id, verify))
        except SessionMismatchError as exc:
            self._fail_session(exc)
            raise
        except Exception:
            self._request_fail_channel(report_id)
            raise
        else:
            with self._waiters_lock:
                self._info_checks.pop(report_id, None)
                self._unresolved_channel_recovery.discard(report_id)

    def _verify_info(self, report_id: int, verify: Callable[[], object]) -> object:
        with self._waiters_lock:
            deadline = self._initial_info_deadlines.pop(report_id, None)
            if deadline is None:
                deadline = self._transport._boottime() + _INFO_VERIFICATION_S
            self._info_verifications[report_id] = deadline
        try:
            return self.checked_info_read(report_id, verify)
        finally:
            with self._waiters_lock:
                self._info_verifications.pop(report_id, None)

    def checked_info_read(
        self,
        report_id: int,
        read: Callable[[], _Snapshot],
    ) -> _Snapshot:
        self.check_info_deadline(report_id)
        snapshot = read()
        self.check_info_deadline(report_id)
        return snapshot

    def check_info_deadline(self, report_id: int) -> None:
        with self._waiters_lock:
            deadline = self._info_verifications.get(report_id)
        if deadline is not None and self._transport._boottime() >= deadline:
            raise TransportError("post-command INFO verification deadline expired")

    def _request_start(
        self,
        report_id: int,
        make_request: Callable[[int], _Request],
        *,
        recovery_reset: bool = False,
    ) -> tuple[bytes, ...]:
        """Reserve a sequence and return Output reports."""
        with self._request_lock:
            channel = self._request_channel(report_id)
            if channel.failed and not recovery_reset:
                raise TransportError("channel status must be checked after a transport failure")
            if not recovery_reset:
                _require_recovered(channel.recovery_status)
            if channel.pending is not None:
                raise ValueError("channel already has an outstanding request")
            if channel.info_check_pending:
                raise ValueError("post-command INFO check is required")
            sequence = channel.last_sequence % 0xFFFF + 1
            request = make_request(sequence)
            message = request.encode()
            try:
                header = StreamHeader.decode(message)
            except TransportError as exc:
                raise ValueError("invalid request message") from exc
            if header.seq != sequence or header.status:
                raise ValueError("request has an invalid sequence or status")
            frames = fragment_message(
                report_id, message, self._channels[report_id].max_message_size
            )
            channel.pending = _Pending(
                request,
                header,
                ResponseReassembler(report_id, self._channels[report_id].max_message_size),
                channel.last_sequence,
                channel.failed,
                channel.recovery_status,
            )
            channel.last_sequence = sequence
            channel.failed = False
            if recovery_reset:
                channel.recovery_status = 0
            return frames

    def _request_feed(self, report: bytes) -> tuple[int, object] | None:
        """Validate one Input report and return a completed response."""
        with self._request_lock:
            if not isinstance(report, bytes) or not report or report[0] not in self._channels:
                outstanding = self._request_fail_all_locked()
                if outstanding:
                    error = CompletionUnknownError(
                        "Input report has no identifiable channel; "
                        "outstanding completion is unknown"
                    )
                    error.affected_report_ids = outstanding
                    raise error
                raise TransportError("Input report has no identifiable channel")
            report_id = report[0]
            channel = self._channels[report_id]._request_state
            if channel.failed:
                return None
            pending = channel.pending
            if pending is None:
                channel.failed = True
                channel.failure_generation += 1
                raise TransportError("unsolicited Input report")
            try:
                message = pending.response.feed(report)
                if message is None:
                    return None
                header = StreamHeader.decode(message)
                if (
                    header.seq != pending.header.seq
                    or header.cmd != pending.header.cmd
                    or header.target != pending.header.target
                ):
                    raise TransportError("response does not match request")
                result = pending.request.parse_response(message)
            except BaseException as exc:
                channel.pending = None
                channel.failed = True
                channel.failure_generation += 1
                if not isinstance(exc, Exception):
                    raise
                raise CompletionUnknownError("invalid response; completion is unknown") from exc
            channel.pending = None
            if header.status in (0x0A, 0x15):
                channel.recovery_status = header.status
            channel.info_check_pending = header.status == 0 and getattr(
                pending.request, "requires_info", False
            )
            channel.info_result = result if channel.info_check_pending else None
            return report_id, result

    def _request_cancel_unsubmitted(self, report_id: int) -> None:
        """Release a reservation only when no Output was started."""
        with self._request_lock:
            channel = self._request_channel(report_id)
            if channel.pending is None or channel.failed:
                raise TransportError("unsubmitted request can no longer be released")
            channel.last_sequence = channel.pending.previous_sequence
            channel.failed = channel.pending.previous_failed
            channel.recovery_status = channel.pending.previous_recovery_status
            channel.pending = None

    def _request_confirm_info(self, report_id: int, verify: Callable[[], object]) -> None:
        with self._request_lock:
            channel = self._request_channel(report_id)
            if channel.failed:
                raise TransportError("channel status must be checked after a transport failure")
            if not channel.info_check_pending:
                raise ValueError("no INFO check is pending")
        try:
            result = verify()
        except SessionMismatchError as exc:
            with self._request_lock:
                exc.affected_report_ids = self._request_fail_all_locked()
            raise
        if result is not None:
            raise ValueError("INFO verifier must return None or raise on failure")
        with self._request_lock:
            if channel.failed:
                raise TransportError("channel status must be checked after a transport failure")
            channel.info_check_pending = False
            channel.info_result = None

    def _request_info_result(self, report_id: int) -> object:
        with self._request_lock:
            channel = self._request_channel(report_id)
            if not channel.info_check_pending:
                raise ValueError("no INFO check is pending")
            return channel.info_result

    def _request_has_pending_info(self, report_id: int) -> bool:
        with self._request_lock:
            return self._request_channel(report_id).info_check_pending

    def _request_recovery_status(self, report_id: int) -> int:
        with self._request_lock:
            return self._request_channel(report_id).recovery_status

    def _request_fail_all(self) -> tuple[int, ...]:
        with self._request_lock:
            return self._request_fail_all_locked()

    def _request_fail_all_locked(self) -> tuple[int, ...]:
        outstanding = tuple(
            report_id
            for report_id, channel in self._channels.items()
            if channel._request_state.pending is not None
        )
        for channel in self._channels.values():
            state = channel._request_state
            state.pending = None
            state.failed = True
            state.failure_generation += 1
        return outstanding

    def _request_fail_channel(self, report_id: int) -> bool:
        with self._request_lock:
            channel = self._request_channel(report_id)
            outstanding = channel.pending is not None
            channel.pending = None
            channel.failed = True
            channel.failure_generation += 1
            return outstanding

    def _request_recovery_state(self, report_id: int) -> tuple[int, bool] | None:
        with self._request_lock:
            channel = self._request_channel(report_id)
            if not channel.failed:
                return None
            return channel.failure_generation, channel.info_check_pending

    def _request_generation(self, report_id: int) -> int:
        with self._request_lock:
            return self._request_channel(report_id).failure_generation

    def _request_validate_generation(self, report_id: int, generation: int) -> None:
        with self._request_lock:
            channel = self._request_channel(report_id)
            if channel.failed or channel.failure_generation != generation:
                raise TransportError("channel changed while checking status")

    def _request_recover(self, report_id: int, generation: int, info_verified: bool) -> None:
        with self._request_lock:
            channel = self._request_channel(report_id)
            if not channel.failed or channel.failure_generation != generation:
                raise TransportError("channel changed while checking status")
            if channel.info_check_pending and not info_verified:
                raise TransportError("post-command INFO check is still required")
            channel.info_check_pending = False
            channel.info_result = None
            channel.failed = False

    def _request_channel(self, report_id: int) -> _RequestState:
        try:
            return self._channels[report_id]._request_state
        except KeyError as exc:
            raise ValueError("channel is not registered") from exc


class HidChannel:
    """One shared API context for an independently serialized channel."""

    def __init__(
        self,
        owner: HidChannels,
        report_id: int,
        max_message_size: int,
        operation_ms: int,
        lock: RLock,
    ) -> None:
        if not isinstance(operation_ms, int) or isinstance(operation_ms, bool) or operation_ms < 0:
            raise ValueError("invalid operation time limit")
        self._owner = owner
        self.report_id = report_id
        ResponseReassembler(report_id, max_message_size)
        self._request_state = _RequestState(0)
        self.max_message_size = max_message_size
        self.operation_ms = operation_ms
        self._lock = lock
        self._fixed_settings: dict[str, object] = {}
        self._blocked_reason: str | None = None
        self._info_observer: Callable[[bytes], None] | None = None
        self._lifecycle_callbacks: dict[object, Callable[[object], None]] = {}

    def bind_setting(self, name: str, value: object) -> None:
        with self._lock:
            if name in self._fixed_settings and self._fixed_settings[name] != value:
                raise ValueError(f"conflicting channel setting: {name}")
            self._fixed_settings[name] = value

    def has_setting(self, name: str) -> bool:
        with self._lock:
            return name in self._fixed_settings

    def block(self, reason: str) -> None:
        """Fence this channel for the session without losing the original outcome."""
        with self._lock:
            self._blocked_reason = reason

    def _require_unblocked(self) -> None:
        if self._blocked_reason is not None:
            raise UnsupportedOperationError(self._blocked_reason)

    def bind_lifecycle(self, key: object, callback: Callable[[object], None]) -> None:
        with self._owner._waiters_lock:
            if self._lifecycle_callbacks and key not in self._lifecycle_callbacks:
                raise ValueError("a channel already has a different lifecycle coordinator")
            self._lifecycle_callbacks.setdefault(key, callback)

    def bind_info_observer(self, observer: Callable[[bytes], None]) -> None:
        """Bind the bus observer once for this shared channel context."""
        with self._lock:
            if self._info_observer is None:
                self._info_observer = observer

    def observe_info_report(self, report: bytes) -> None:
        with self._lock:
            if self._info_observer is not None:
                self._info_observer(report)

    def _validate_limits(self, max_message_size: int, operation_ms: int) -> None:
        if self.max_message_size != max_message_size or self.operation_ms != operation_ms:
            raise ValueError("channel is already registered with different limits")

    def exchange(
        self,
        make_request: Callable[[int], _Request],
        *,
        verify_info: Callable[[object], None] | None = None,
        recovery_reset: bool = False,
    ) -> object:
        with self._lock:
            self._require_unblocked()
            return self._owner.exchange(
                self.report_id,
                self.operation_ms,
                make_request,
                verify_info,
                recovery_reset=recovery_reset,
            )

    def control(
        self,
        make_request: Callable[[int], _Request],
        verify_info: Callable[[object], _Snapshot],
        verify_failure: Callable[[], None],
    ) -> _Snapshot:
        """Submit one explicit control and retain its mandatory INFO verification."""
        verified: list[_Snapshot] = []

        def verify(result: object) -> None:
            verified.append(verify_info(result))

        def check_failure() -> None:
            try:
                verify_failure()
            except BaseException:
                self.block("control failure: previous settings are not confirmed")
                raise

        def record_failure(result: object, error: BaseException, not_submitted: bool) -> None:
            status = result[0] if isinstance(result, tuple) and len(result) == 2 else result
            if control_execution_failed(status):
                _cleanup_preserving_error(check_failure, error, action="Control failure INFO check")
            elif (
                not not_submitted and status != 0 and not control_rejected_before_execution(status)
            ):
                self.block("control outcome is unknown; channel cannot be reused")

        try:
            result = self.exchange(make_request, verify_info=verify)
        except BaseException as error:
            record_failure(
                _evidence(error, "request_result"),
                error,
                bool(_evidence(error, "request_not_submitted")),
            )
            raise
        status = result[0] if isinstance(result, tuple) and len(result) == 2 else result
        if type(status) is not int:
            self.block("control outcome is unknown; channel cannot be reused")
            raise TransportError("invalid channel control result")
        if status:
            failure = DeviceError(status, 0)
            record_failure(result, failure, False)
            raise failure
        try:
            self.confirm_info(lambda: verify(result))
        except BaseException as error:
            _attach(error, "control_result", result)
            raise
        return verified[-1]

    def validate_request(self, make_request: Callable[[int], _Request]) -> None:
        """Reject a request that the backend cannot submit safely."""
        message = make_request(1).encode()
        frames = fragment_message(self.report_id, message, self.max_message_size)
        if len(frames) != 1:
            raise UnsupportedOperationError(
                "HID backend does not support fragmented Output requests"
            )

    @contextmanager
    def operation(self) -> Iterator[None]:
        """Serialize a fresh INFO check and its dependent control or transfer."""
        with self._lock:
            self._require_unblocked()
            with self._owner._waiters_lock:
                if self._owner._closed:
                    raise TransportError("HID session is closed")
                if self._owner._reset_barrier:
                    raise TransportError("adapter session is fenced")
                self._owner._active_channel_operations += 1
            try:
                yield
            finally:
                with self._owner._waiters_lock:
                    self._owner._active_channel_operations -= 1

    def confirm_info(self, verify: Callable[[], object]) -> None:
        with self._lock:
            self._owner.confirm_info(self.report_id, verify)

    def checked_info_read(self, read: Callable[[], _Snapshot]) -> _Snapshot:
        return self._owner.checked_info_read(self.report_id, read)

    def generation(self) -> int:
        return self._owner._request_generation(self.report_id)

    def observe_info(self, *, unresolved_reset: bool = False) -> None:
        """Invalidate stream recovery state after an external INFO observation."""
        self._owner.invalidate_observed_channel(
            self.report_id, if_no_pending=True, unresolved_reset=unresolved_reset
        )

    def recover(self, read_status: Callable[[], None], observed: int) -> int:
        with self._lock:
            self._require_unblocked()
            return self._owner.recover(self.report_id, read_status, observed)

    def fail_session(self, cause: Exception) -> None:
        self._owner._fail_session(cause)

    def invalidate(self) -> None:
        self._owner.invalidate(self.report_id)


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


def _close_device(device: HidDevice) -> None:
    try:
        device.close()
    except TransportError:
        raise
    except OSError as exc:
        raise TransportError("failed to close HID interface") from exc


def _close_devices(devices: tuple[HidDevice, ...]) -> None:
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


class HidTransport:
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

    def __enter__(self) -> HidTransport:
        if self._closed:
            raise ValueError("adapter is closed")
        return self

    def __exit__(self, exc_type: object, exc: BaseException | None, traceback: object) -> None:
        _cleanup_preserving_error(self.close, exc)

    @property
    def selector(self) -> str:
        return os.fsdecode(self._path)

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
            try:
                report = self._read_feature(report_id)
            except InvalidFeatureReportError:
                self.invalidate_info(report_id)
                raise
            if report_id + 1 in self._data_report_ids and channel_reset_pending(report):
                self.invalidate_info(report_id, unresolved_reset=True)
            channel = self.existing_channel(report_id + 1)
            if channel is not None:
                channel.observe_info_report(report)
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

    @contextmanager
    def _reset_submission(self) -> Iterator[None]:
        """Fence the shared interface for one adapter-authorized reset write."""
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
            yield

    def _write_feature_report(self, report: bytes) -> int:
        return self._native_pool.management.invoke(
            lambda: self._send_feature_report(report), _NATIVE_FEATURE_TIMEOUT_S
        )

    def _complete_protocol_write_discovery(self) -> None:
        if self._write_discovery_done:
            return
        raw = self._native_pool.management.invoke(
            self._read_report_descriptor,
            _NATIVE_FEATURE_TIMEOUT_S,
        )
        validate_report_declarations(
            read_report_declarations(raw), self.identity.report_declarations()
        )
        self._write_discovery_done = True

    def _read_report_descriptor(self) -> bytes:
        with self._device_lock:
            return read_report_descriptor(self._device)

    def _send_feature_report(self, report: bytes) -> int:
        if not callable(getattr(self._device, "send_feature_report", None)):
            raise UnsupportedOperationError("HID backend cannot write Feature reports")
        with self._device_lock:
            return self._device.send_feature_report(report)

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
            _require_output_safety(
                self._supports_output_input_initiation_ordering,
                self._supports_clean_traffic_boundary,
            )
            raise UnsupportedOperationError(_BUS_IO_LIMITATION)
        if report_id not in self._data_report_ids:
            raise ValueError("data report is not advertised by Device Identity")
        return self._channels.channel(report_id, max_message_size, operation_ms)

    def existing_channel(self, report_id: int) -> HidChannel | None:
        return self._channels.existing_channel(report_id) if self._channels is not None else None

    def complete_discovery(self, *, auto_bus_io: bool = False) -> None:
        if self._closed:
            raise ValueError("adapter is closed")
        _validate_reset_ready(self._read_feature(0x02))
        _check_discovery_deadline(self._discovery_deadline)
        if auto_bus_io and (
            self._supports_output_input_initiation_ordering
            and self._supports_clean_traffic_boundary
        ):
            self._complete_protocol_write_discovery()
            _check_discovery_deadline(self._discovery_deadline)
            self._bus_io = True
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
