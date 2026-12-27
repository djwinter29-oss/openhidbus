"""Hardware-independent tracking of channel requests and Input reports."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from threading import RLock
from typing import Protocol

from ..errors import CompletionUnknownError, SessionMismatchError, TransportError
from ..protocol.hid import ResponseReassembler, fragment_message
from ..protocol.stream import StreamHeader


class _Request(Protocol):
    def encode(self) -> bytes: ...

    def parse_response(self, message: bytes) -> object: ...


@dataclass
class _Pending:
    request: _Request
    header: StreamHeader
    response: ResponseReassembler


@dataclass
class _Channel:
    maximum: int
    last_sequence: int
    pending: _Pending | None = None
    failed: bool = False
    info_check: object | None = None


class _RequestTracker:
    """Track requests on channels whose ownership and history are established.

    The caller supplies advertised data report IDs, validated message limits,
    and trusted last-sent sequences (zero means no request in this session).
    This object neither sends reports nor establishes or recovers a session.
    Its caller must serialize actual writes and enforce deadlines and channel
    eligibility. After a successful control command, the tracker blocks the
    channel until the caller verifies the required fresh INFO.
    """

    def __init__(self, channels: Mapping[int, tuple[int, int]]) -> None:
        if not channels:
            raise ValueError("at least one channel is required")
        self._channels: dict[int, _Channel] = {}
        self._lock = RLock()
        for report_id, (maximum, sequence) in channels.items():
            ResponseReassembler(report_id, maximum)
            if (
                not isinstance(sequence, int)
                or isinstance(sequence, bool)
                or not 0 <= sequence <= 0xFFFF
            ):
                raise ValueError("invalid last sequence")
            self._channels[report_id] = _Channel(maximum, sequence)

    def start(
        self, report_id: int, make_request: Callable[[int], _Request]
    ) -> tuple[bytes, ...]:
        """Reserve a sequence and return frames; sending remains caller-owned."""
        with self._lock:
            channel = self._channel(report_id)
            if channel.failed:
                raise TransportError("channel cannot be reused after a transport failure")
            if channel.pending is not None:
                raise ValueError("channel already has an outstanding request")
            if channel.info_check is not None:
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
        """Validate one canonical Input report and return a completed result."""
        with self._lock:
            if not isinstance(report, bytes) or not report or report[0] not in self._channels:
                outstanding = self.fail_all()
                if outstanding:
                    error = CompletionUnknownError(
                        "Input report has no identifiable channel; outstanding completion is unknown"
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
                if not isinstance(exc, Exception):
                    raise
                raise CompletionUnknownError("invalid response; completion is unknown") from exc
            channel.pending = None
            commands = (0x21, 0x22) if report_id < 0x40 else (0x41, 0x42, 0x43)
            if header.status == 0 and header.cmd in commands:
                channel.info_check = object()
            return report_id, result

    def confirm_info(self, report_id: int, verify: Callable[[], object]) -> None:
        """Verify fresh INFO, returning None on success, before releasing a channel."""
        with self._lock:
            channel = self._channel(report_id)
            if channel.failed:
                raise TransportError("channel cannot be reused after a transport failure")
            check = channel.info_check
            if check is None:
                raise ValueError("no INFO check is pending")
        try:
            result = verify()
        except SessionMismatchError as exc:
            exc.affected_report_ids = self.fail_all()
            raise
        if result is not None:
            raise ValueError("INFO verifier must return None or raise on failure")
        with self._lock:
            if channel.failed:
                raise TransportError("channel cannot be reused after a transport failure")
            if channel.info_check is not check:
                raise ValueError("INFO check is no longer pending")
            channel.info_check = None

    def fail_all(self) -> tuple[int, ...]:
        """Invalidate every channel and return IDs with outstanding requests."""
        with self._lock:
            outstanding = tuple(
                report_id for report_id, channel in self._channels.items()
                if channel.pending is not None
            )
            for channel in self._channels.values():
                channel.pending = None
                channel.failed = True
            return outstanding

    def fail_channel(self, report_id: int) -> bool:
        """Invalidate a channel and report whether it had an outstanding request."""
        with self._lock:
            channel = self._channel(report_id)
            outstanding = channel.pending is not None
            channel.pending = None
            channel.failed = True
            return outstanding

    def _channel(self, report_id: int) -> _Channel:
        try:
            return self._channels[report_id]
        except KeyError as exc:
            raise ValueError("channel is not registered") from exc
