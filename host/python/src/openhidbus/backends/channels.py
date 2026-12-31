# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Generic concurrent channel streams sharing one HID interface."""

from asyncio import CancelledError as AsyncCancelledError
from collections.abc import Callable, Iterator
from concurrent.futures import CancelledError
from contextlib import contextmanager
from threading import Condition, Lock, RLock
from typing import TYPE_CHECKING, NoReturn, TypeVar

from openhidbus.backends.requests import _ExchangeWaiter, _Request
from openhidbus.backends.tracking import _RequestTracker, _require_recovered
from openhidbus.codecs import fragment_message
from openhidbus.errors import (
    CompletionUnknownError,
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
    _attach,
    _evidence,
)

if TYPE_CHECKING:
    from openhidbus.backends.hidapi_backend import HidApiBackend


_READ_SLICE_MS = 20
_INFO_VERIFICATION_S = 5.0
DEFAULT_TOTAL_WAIT_ALLOWANCE_MS = 31_000
_Snapshot = TypeVar("_Snapshot")


def _control_rejected_before_execution(status: object) -> bool:
    return (
        isinstance(status, int)
        and not isinstance(status, bool)
        and status in (0x01, 0x04, 0x05, 0x06, 0x09, 0x0A)
    )


def _control_execution_failed(status: object) -> bool:
    return isinstance(status, int) and not isinstance(status, bool) and status in (0x13, 0x14)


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
        backend: "HidApiBackend",
        *,
        supports_output_input_initiation_ordering: bool = False,
        supports_clean_traffic_boundary: bool = False,
        total_wait_allowance_ms: int = DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
    ) -> None:
        validate_total_wait_allowance(total_wait_allowance_ms)
        self._backend = backend
        self._supports_output_input_initiation_ordering = supports_output_input_initiation_ordering
        self._supports_clean_traffic_boundary = supports_clean_traffic_boundary
        self._total_wait_allowance_ms = total_wait_allowance_ms
        self._tracker = _RequestTracker()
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
        self._info_drift: set[int] = set()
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

    def channel(self, report_id: int, max_message_size: int, operation_ms: int) -> "HidChannel":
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
                self._tracker.register(report_id, max_message_size)
                if self._session_failed:
                    self._tracker.fail_channel(report_id)
                self._channels[report_id] = channel
            return channel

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
            frames = self._tracker.start(report_id, make_request, recovery_reset=recovery_reset)
            self._info_checks.pop(report_id, None)
            self._initial_info_deadlines.pop(report_id, None)
            if verify_info is not None:
                self._info_checks[report_id] = lambda: verify_info(
                    self._tracker.info_result(report_id)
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
                        self._tracker.cancel_unsubmitted(report_id)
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
        _require_recovered(self._tracker.recovery_status(report_id))
        if report_id in self._unresolved_channel_recovery:
            raise TransportError("channel recovery is unresolved; channel cannot be reused")

    def _write_frames(
        self,
        report_id: int,
        waiter: _ExchangeWaiter,
        frames: tuple[bytes, ...],
        operation_ms: int,
    ) -> float:
        """Hand off Output frames and return the request's total-wait deadline."""
        self._require_single_output(frames)
        with self._write_lock:
            total_wait = (operation_ms + self._total_wait_allowance_ms) / 1000
            deadline = self._backend._boottime() + total_wait
            with self._waiters_lock:
                waiter.deadline = deadline
            for frame in frames:
                with self._waiters_lock:
                    if frame[1] & 0x02:
                        self._await_read_idle_locked(deadline)
                    if waiter.event.is_set():
                        break
                    if waiter.output_started and self._expire_waiter_locked(
                        report_id, waiter, self._backend._boottime()
                    ):
                        break
                    waiter.output_started = True
                    if frame[1] & 0x02:
                        waiter.end_handed_off = True
                        waiter.overlapping_read = self._active_read
                end_frame = bool(frame[1] & 0x02)
                self._submit_frame(report_id, waiter, frame, deadline, end_frame)
                if end_frame:
                    with self._waiters_lock:
                        completed_at = self._backend._boottime()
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
        end_frame: bool,
    ) -> None:
        def mark_started() -> None:
            self._mark_end_invoked(report_id, waiter)

        on_start: Callable[[], None] | None = mark_started if end_frame else None
        written = self._backend._write_report_with_deadline(
            frame,
            deadline,
            on_start=on_start,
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
                self._tracker.cancel_unsubmitted(report_id)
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
                remaining = deadline - self._backend._boottime()
                if remaining <= 0:
                    return
                self._read_idle.wait(min(remaining, _READ_SLICE_MS / 1000))
        finally:
            self._handoff_pending -= 1
            if not self._handoff_pending:
                self._read_idle.notify_all()

    def _await_response(self, report_id: int, waiter: _ExchangeWaiter, deadline: float) -> object:
        while not waiter.event.is_set():
            remaining = deadline - self._backend._boottime()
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
                        remaining = deadline - self._backend._boottime()
                        if remaining <= 0:
                            continue
                    if self._held_input is None:
                        self._read_slice(remaining, deadline)
                    if self._held_input is not None:
                        raw, read_number = self._held_input
                        observed_at = self._backend._boottime()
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
                wait_s = deadline - self._backend._boottime()
                if wait_s <= 0:
                    break
                self._read_idle.wait(min(wait_s, _READ_SLICE_MS / 1000))
            self._read_number += 1
            read_number = self._read_number
            self._active_read = read_number
        try:
            timeout_ms = min(_READ_SLICE_MS, max(1, int(remaining * 1000)))
            raw = self._backend._read_report_with_deadline(64, timeout_ms, deadline)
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
                result = self._tracker.feed(report)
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
            commit_at = self._backend._boottime()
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
            and self._tracker.has_pending_info(report_id)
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
        self._tracker.fail_channel(report_id)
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
            self._tracker.fail_channel(report_id)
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
        self._tracker.fail_all()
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
                observed_at = self._backend._boottime()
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
                if if_no_pending and self._tracker.has_pending_info(report_id):
                    if report_id not in self._info_verifications:
                        self._info_drift.add(report_id)
                    return
                self._info_drift.add(report_id)
                if self._tracker.recovery_state(report_id) is not None:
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
            _require_recovered(self._tracker.recovery_status(report_id))
            if report_id in self._unresolved_channel_recovery:
                raise TransportError("channel recovery is unresolved; channel cannot be reused")
            state = self._tracker.recovery_state(report_id)
            generation = self._tracker.generation(report_id)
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
                self._tracker.recover(report_id, generation, info_pending)
                self._info_checks.pop(report_id, None)
                self._session_failed = False
            else:
                self._tracker.validate_generation(report_id, generation)
            return generation

    def confirm_info(self, report_id: int, verify: Callable[[], object]) -> None:
        with self._waiters_lock:
            self._info_checks[report_id] = verify
        try:
            self._tracker.confirm_info(report_id, lambda: self._verify_info(report_id, verify))
        except SessionMismatchError as exc:
            self._fail_session(exc)
            raise
        except Exception:
            self._tracker.fail_channel(report_id)
            raise
        else:
            with self._waiters_lock:
                self._info_checks.pop(report_id, None)
                self._unresolved_channel_recovery.discard(report_id)

    def _verify_info(self, report_id: int, verify: Callable[[], object]) -> object:
        with self._waiters_lock:
            deadline = self._initial_info_deadlines.pop(report_id, None)
            if deadline is None:
                deadline = self._backend._boottime() + _INFO_VERIFICATION_S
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
        if deadline is not None and self._backend._boottime() >= deadline:
            raise TransportError("post-command INFO verification deadline expired")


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
        self.max_message_size = max_message_size
        self.operation_ms = operation_ms
        self._lock = lock
        self._fixed_settings: dict[str, object] = {}
        self._bus_state: object | None = None
        self._lifecycle_callbacks: dict[object, Callable[[object], None]] = {}

    def bind_setting(self, name: str, value: object) -> None:
        with self._lock:
            if name in self._fixed_settings and self._fixed_settings[name] != value:
                raise ValueError(f"conflicting channel setting: {name}")
            self._fixed_settings[name] = value

    def bind_lifecycle(self, key: object, callback: Callable[[object], None]) -> None:
        with self._owner._waiters_lock:
            if self._lifecycle_callbacks and key not in self._lifecycle_callbacks:
                raise ValueError("a channel already has a different lifecycle coordinator")
            self._lifecycle_callbacks.setdefault(key, callback)

    def shared_bus_state(self, initial: object) -> object:
        with self._lock:
            if self._bus_state is None:
                self._bus_state = initial
            return self._bus_state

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
            return self._owner.exchange(
                self.report_id,
                self.operation_ms,
                make_request,
                verify_info,
                recovery_reset=recovery_reset,
            )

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
        """Serialize a preparation sequence and its final bus exchange."""
        with self._lock:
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
        return self._owner._tracker.generation(self.report_id)

    def take_info_drift(self) -> bool:
        with self._owner._waiters_lock:
            if self.report_id not in self._owner._info_drift:
                return False
            self._owner._info_drift.remove(self.report_id)
            return True

    def observe_info(self, *, unresolved_reset: bool = False) -> None:
        """Invalidate cached state after an external INFO observation."""
        self._owner.invalidate_observed_channel(
            self.report_id, if_no_pending=True, unresolved_reset=unresolved_reset
        )

    def recover(self, read_status: Callable[[], None], observed: int) -> int:
        with self._lock:
            return self._owner.recover(self.report_id, read_status, observed)

    def fail_session(self, cause: Exception) -> None:
        self._owner._fail_session(cause)

    def invalidate(self) -> None:
        self._owner.invalidate(self.report_id)
