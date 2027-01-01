# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Per-channel request sequencing, reassembly and recovery state."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from threading import Lock

from openhidbus.adapter.runtime.api import Request as _Request
from openhidbus.adapter.runtime.requests import _Pending
from openhidbus.errors import (
    CompletionUnknownError,
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
)
from openhidbus.ohbp.codec import ResponseReassembler, StreamHeader, fragment_message


def _require_recovered(status: int) -> None:
    if status == 0x15:
        raise UnsupportedOperationError("channel outcome is unknown; recovery is required")
    if status == 0x0A:
        raise UnsupportedOperationError("channel was inhibited; recovery is required")


@dataclass
class _ChannelState:
    maximum: int
    last_sequence: int
    pending: _Pending | None = None
    failed: bool = False
    info_check_pending: bool = False
    info_result: object | None = None
    failure_generation: int = 0
    recovery_status: int = 0


class _RequestTracker:
    """Correlate channel requests and Input reports for one HID session."""

    def __init__(self, channels: Mapping[int, tuple[int, int]] | None = None) -> None:
        self._channels: dict[int, _ChannelState] = {}
        self._lock = Lock()
        for report_id, (maximum, sequence) in (channels or {}).items():
            self.register(report_id, maximum, sequence)

    def register(self, report_id: int, maximum: int, sequence: int = 0) -> None:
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
        self,
        report_id: int,
        make_request: Callable[[int], _Request],
        *,
        recovery_reset: bool = False,
    ) -> tuple[bytes, ...]:
        """Reserve a sequence and return Output reports."""
        with self._lock:
            channel = self._channel(report_id)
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
            frames = fragment_message(report_id, message, channel.maximum)
            channel.pending = _Pending(
                request,
                header,
                ResponseReassembler(report_id, channel.maximum),
                channel.last_sequence,
                channel.failed,
                channel.recovery_status,
            )
            channel.last_sequence = sequence
            channel.failed = False
            if recovery_reset:
                channel.recovery_status = 0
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
                raise CompletionUnknownError("invalid response; completion is unknown") from exc
            channel.pending = None
            if header.status in (0x0A, 0x15):
                channel.recovery_status = header.status
            channel.info_check_pending = header.status == 0 and getattr(
                pending.request, "requires_info", False
            )
            channel.info_result = result if channel.info_check_pending else None
            return report_id, result

    def cancel_unsubmitted(self, report_id: int) -> None:
        """Release a reservation only when no Output was started."""
        with self._lock:
            channel = self._channel(report_id)
            if channel.pending is None or channel.failed:
                raise TransportError("unsubmitted request can no longer be released")
            channel.last_sequence = channel.pending.previous_sequence
            channel.failed = channel.pending.previous_failed
            channel.recovery_status = channel.pending.previous_recovery_status
            channel.pending = None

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

    def has_pending_info(self, report_id: int) -> bool:
        with self._lock:
            return self._channel(report_id).info_check_pending

    def recovery_status(self, report_id: int) -> int:
        with self._lock:
            return self._channel(report_id).recovery_status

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
