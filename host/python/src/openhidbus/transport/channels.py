"""Generic concurrent channel streams sharing one HID interface."""

import secrets
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import Event, Lock, RLock
from typing import TYPE_CHECKING, Protocol

from openhidbus.errors import (
    CompletionUnknownError,
    SessionMismatchError,
    TransportError,
)
from openhidbus.transport.protocol import (
    ResponseReassembler,
    StreamHeader,
    fragment_message,
)

if TYPE_CHECKING:
    from openhidbus.transport.session import HidSession


_READ_SLICE_MS = 100
_TOTAL_WAIT_ALLOWANCE_MS = 31_000


class _Request(Protocol):
    def encode(self) -> bytes: ...

    def parse_response(self, message: bytes) -> object: ...

@dataclass
class _Pending:
    request: _Request
    header: StreamHeader
    response: ResponseReassembler


@dataclass
class _ChannelState:
    maximum: int
    last_sequence: int
    pending: _Pending | None = None
    failed: bool = False
    info_check_pending: bool = False
    info_result: object | None = None
    failure_generation: int = 0


class _RequestTracker:
    """Correlate channel requests and Input reports for one HID session."""

    def __init__(self, channels: Mapping[int, tuple[int, int]] | None = None) -> None:
        self._channels: dict[int, _ChannelState] = {}
        self._lock = Lock()
        for report_id, (maximum, sequence) in (channels or {}).items():
            self.register(report_id, maximum, sequence)

    def register(
        self, report_id: int, maximum: int, sequence: int = 0
    ) -> None:
        with self._lock:
            ResponseReassembler(report_id, maximum)
            if (
                not isinstance(sequence, int)
                or isinstance(sequence, bool)
                or not 0 <= sequence <= 0xFFFF
            ):
                raise ValueError("invalid last sequence")
            previous = self._channels.get(report_id)
            if previous is not None:
                if previous.maximum != maximum:
                    raise ValueError("channel is already registered with different limits")
                return
            self._channels[report_id] = _ChannelState(maximum, sequence)

    def start(
        self, report_id: int, make_request: Callable[[int], _Request]
    ) -> tuple[bytes, ...]:
        """Reserve a sequence and return Output reports."""
        with self._lock:
            channel = self._channel(report_id)
            if channel.failed:
                raise TransportError("channel status must be checked after a transport failure")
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
            frames = fragment_message(report_id, message, channel.maximum)
            channel.last_sequence = sequence
            channel.pending = _Pending(
                request, header, ResponseReassembler(report_id, channel.maximum)
            )
            return frames

    def feed(self, report: bytes) -> tuple[int, object] | None:
        """Validate one Input report and return a completed response."""
        with self._lock:
            if not isinstance(report, bytes) or not report or report[0] not in self._channels:
                outstanding = self._fail_all()
                if outstanding:
                    error = CompletionUnknownError(
                        "Input report has no identifiable channel; "
                        "outstanding completion is unknown"
                    )
                    error.affected_report_ids = outstanding
                    raise error
                raise TransportError("Input report has no identifiable channel")
            report_id = report[0]
            channel = self._channels[report_id]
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
                raise CompletionUnknownError(
                    "invalid response; completion is unknown"
                ) from exc
            channel.pending = None
            channel.info_check_pending = (
                header.status == 0 and getattr(pending.request, "requires_info", False)
            )
            channel.info_result = result if channel.info_check_pending else None
            return report_id, result

    def confirm_info(self, report_id: int, verify: Callable[[], object]) -> None:
        with self._lock:
            channel = self._channel(report_id)
            if channel.failed:
                raise TransportError("channel status must be checked after a transport failure")
            if not channel.info_check_pending:
                raise ValueError("no INFO check is pending")
        try:
            result = verify()
        except SessionMismatchError as exc:
            with self._lock:
                exc.affected_report_ids = self._fail_all()
            raise
        if result is not None:
            raise ValueError("INFO verifier must return None or raise on failure")
        with self._lock:
            if channel.failed:
                raise TransportError("channel status must be checked after a transport failure")
            channel.info_check_pending = False
            channel.info_result = None

    def info_result(self, report_id: int) -> object:
        with self._lock:
            channel = self._channel(report_id)
            if not channel.info_check_pending:
                raise ValueError("no INFO check is pending")
            return channel.info_result

    def fail_all(self) -> tuple[int, ...]:
        with self._lock:
            return self._fail_all()

    def _fail_all(self) -> tuple[int, ...]:
        outstanding = tuple(
            report_id
            for report_id, channel in self._channels.items()
            if channel.pending is not None
        )
        for channel in self._channels.values():
            channel.pending = None
            channel.failed = True
            channel.failure_generation += 1
        return outstanding

    def fail_channel(self, report_id: int) -> bool:
        with self._lock:
            channel = self._channel(report_id)
            outstanding = channel.pending is not None
            channel.pending = None
            channel.failed = True
            channel.failure_generation += 1
            return outstanding

    def recovery_state(self, report_id: int) -> tuple[int, bool] | None:
        with self._lock:
            channel = self._channel(report_id)
            if not channel.failed:
                return None
            return channel.failure_generation, channel.info_check_pending

    def generation(self, report_id: int) -> int:
        with self._lock:
            return self._channel(report_id).failure_generation

    def validate_generation(self, report_id: int, generation: int) -> None:
        with self._lock:
            channel = self._channel(report_id)
            if channel.failed or channel.failure_generation != generation:
                raise TransportError("channel changed while checking status")

    def recover(self, report_id: int, generation: int, info_verified: bool) -> None:
        with self._lock:
            channel = self._channel(report_id)
            if not channel.failed or channel.failure_generation != generation:
                raise TransportError("channel changed while checking status")
            if channel.info_check_pending and not info_verified:
                raise TransportError("post-command INFO check is still required")
            channel.info_check_pending = False
            channel.info_result = None
            channel.failed = False

    def _channel(self, report_id: int) -> _ChannelState:
        try:
            return self._channels[report_id]
        except KeyError as exc:
            raise ValueError("channel is not registered") from exc


@dataclass
class _ExchangeWaiter:
    event: Event = field(default_factory=Event)
    result: object | None = None
    error: CompletionUnknownError | None = None


class HidChannels:
    """Generic shared Input/Output dispatcher for one direct HID session."""

    def __init__(self, adapter: "HidSession", *, unverified: bool = False) -> None:
        self._adapter = adapter
        self._unverified = unverified
        self._tracker = _RequestTracker()
        self._channel_locks: dict[int, RLock] = {}
        self._write_lock = Lock()
        self._read_lock = Lock()
        self._waiters_lock = Lock()
        self._registration_lock = Lock()
        self._waiters: dict[int, _ExchangeWaiter] = {}
        self._info_checks: dict[int, Callable[[], object]] = {}
        self._channels: dict[int, HidChannel] = {}
        self._session_failed = False
        self._identity_changed = False

    def channel(
        self, report_id: int, max_message_size: int, operation_ms: int
    ) -> "HidChannel":
        """Return the shared generic state for one data report ID."""
        with self._registration_lock:
            previous = self._channels.get(report_id)
            if previous is not None:
                previous._validate_limits(max_message_size, operation_ms)
                return previous
            sequence = secrets.randbelow(0xFFFF) if self._unverified else 0
            with self._waiters_lock:
                self._tracker.register(report_id, max_message_size, sequence)
                if self._session_failed:
                    self._tracker.fail_channel(report_id)
            self._channel_locks[report_id] = RLock()
            channel = HidChannel(self, report_id, max_message_size, operation_ms)
            self._channels[report_id] = channel
            return channel

    def exchange(
        self,
        report_id: int,
        operation_ms: int,
        make_request: Callable[[int], _Request],
        verify_info: Callable[[object], None] | None = None,
    ) -> object:
        waiter = _ExchangeWaiter()
        with self._waiters_lock:
            if self._session_failed:
                raise TransportError("channel status must be checked after a transport failure")
            frames = self._tracker.start(report_id, make_request)
            self._info_checks.pop(report_id, None)
            if verify_info is not None:
                self._info_checks[report_id] = lambda: verify_info(
                    self._tracker.info_result(report_id)
                )
            self._waiters[report_id] = waiter
        try:
            try:
                with self._write_lock:
                    for frame in frames:
                        if waiter.event.is_set():
                            break
                        written = self._adapter._write_report(frame)
                        if written != len(frame):
                            raise OSError("short HID Output write")
            except Exception as exc:
                self._fail_session(exc)
                raise

            total_wait = (operation_ms + _TOTAL_WAIT_ALLOWANCE_MS) / 1000
            deadline = self._adapter._boottime() + total_wait
            while not waiter.event.is_set():
                remaining = deadline - self._adapter._boottime()
                if remaining <= 0:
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
                try:
                    with self._read_lock:
                        if waiter.event.is_set():
                            continue
                        raw = self._adapter._read_report(
                            64, min(_READ_SLICE_MS, max(1, int(remaining * 1000)))
                        )
                        if raw:
                            self._dispatch_input(bytes(raw))
                except Exception as exc:
                    self._fail_session(exc)
                    raise

            if waiter.error is not None:
                raise waiter.error
            return waiter.result
        except BaseException as exc:
            if waiter.error is not None and exc is not waiter.error:
                raise waiter.error from exc
            if not isinstance(exc, Exception) or isinstance(
                exc, CompletionUnknownError
            ):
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

    def _dispatch_input(self, report: bytes) -> None:
        if len(report) != 64:
            self._fail_session(TransportError("HID Input report is not 64 bytes"))
            return
        report_id = report[0]
        with self._waiters_lock:
            try:
                result = self._tracker.feed(report)
                if result is not None:
                    completed_report_id, response = result
                    waiter = self._waiters.get(completed_report_id)
                    if waiter is not None and not waiter.event.is_set():
                        waiter.result = response
                        waiter.event.set()
            except TransportError as exc:
                if report_id in self._channel_locks:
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
                else:
                    self._fail_session_locked(exc)

    def _fail_channel(
        self, report_id: int, error: CompletionUnknownError
    ) -> None:
        with self._waiters_lock:
            self._fail_channel_locked(report_id, error)

    def _fail_channel_locked(
        self, report_id: int, error: CompletionUnknownError
    ) -> None:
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

    def _fail_session_locked(self, cause: Exception) -> None:
        self._session_failed = True
        if isinstance(cause, SessionMismatchError):
            self._identity_changed = True
        outstanding = self._tracker.fail_all()
        affected = tuple(sorted(set(outstanding) | set(self._waiters)))
        for report_id, waiter in self._waiters.items():
            if not waiter.event.is_set():
                waiter.error = self._completion_unknown(
                    "HID session failed; completion is unknown",
                    affected or (report_id,),
                    cause,
                )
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

    def recover(
        self, report_id: int, read_status: Callable[[], None], observed: int
    ) -> int:
        with self._waiters_lock:
            if self._identity_changed:
                raise SessionMismatchError("session changed; rediscovery is required")
            state = self._tracker.recovery_state(report_id)
            generation = self._tracker.generation(report_id)
            if state is None and generation == observed:
                return generation
            info_pending = state[1] if state is not None else False
            verify = self._info_checks.get(report_id)
        try:
            read_status()
            if info_pending:
                if verify is None:
                    raise TransportError("post-command INFO check cannot be verified")
                if verify() is not None:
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

    def confirm_info(
        self, report_id: int, verify: Callable[[], object]
    ) -> None:
        with self._waiters_lock:
            self._info_checks[report_id] = verify
        try:
            self._tracker.confirm_info(report_id, verify)
        except SessionMismatchError as exc:
            self._fail_session(exc)
            raise
        except Exception:
            self._tracker.fail_channel(report_id)
            raise
        else:
            with self._waiters_lock:
                self._info_checks.pop(report_id, None)

class HidChannel:
    """One independently serialized stream on a shared HID session."""

    def __init__(
        self,
        owner: HidChannels,
        report_id: int,
        max_message_size: int,
        operation_ms: int,
    ) -> None:
        if (
            not isinstance(operation_ms, int)
            or isinstance(operation_ms, bool)
            or operation_ms < 0
        ):
            raise ValueError("invalid operation time limit")
        self._owner = owner
        self.report_id = report_id
        self.max_message_size = max_message_size
        self.operation_ms = operation_ms

    def _validate_limits(
        self, max_message_size: int, operation_ms: int
    ) -> None:
        if (
            self.max_message_size != max_message_size
            or self.operation_ms != operation_ms
        ):
            raise ValueError("channel is already registered with different limits")

    def exchange(
        self,
        make_request: Callable[[int], _Request],
        *,
        verify_info: Callable[[object], None] | None = None,
    ) -> object:
        with self._owner._channel_locks[self.report_id]:
            return self._owner.exchange(
                self.report_id, self.operation_ms, make_request, verify_info
            )

    @contextmanager
    def operation(self) -> Iterator[None]:
        """Serialize a preparation sequence and its final bus exchange."""
        with self._owner._channel_locks[self.report_id]:
            yield

    def confirm_info(self, verify: Callable[[], object]) -> None:
        with self._owner._channel_locks[self.report_id]:
            self._owner.confirm_info(self.report_id, verify)

    def generation(self) -> int:
        return self._owner._tracker.generation(self.report_id)

    def recover(self, read_status: Callable[[], None], observed: int) -> int:
        with self._owner._channel_locks[self.report_id]:
            return self._owner.recover(self.report_id, read_status, observed)

    def fail_session(self, cause: Exception) -> None:
        self._owner._fail_session(cause)

    def invalidate(self) -> None:
        self._owner.invalidate(self.report_id)
