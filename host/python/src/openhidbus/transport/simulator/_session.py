"""Request correlation and shared Input demultiplexing for the simulator."""

from collections.abc import Callable
import logging
from threading import Condition, RLock
from time import monotonic

from ...errors import CompletionUnknownError, SessionMismatchError, TransportError
from .._requests import _Request, _RequestTracker
from ._connection import Connection

_logger = logging.getLogger(__name__)


class _ChannelInvalidated(CompletionUnknownError):
    pass


class Session:
    def __init__(self, connection: Connection, channels: dict[int, tuple[int, int]]) -> None:
        self.connection = connection
        self.tracker = _RequestTracker(channels)
        self._report_ids = frozenset(channels)
        self._condition = Condition(RLock())
        self._results: dict[int, object] = {}
        self._channel_errors: dict[int, _ChannelInvalidated] = {}
        self._failed = False
        self._failure_affected: tuple[int, ...] = ()
        self._closed = False

    def _fail(self, additional: tuple[int, ...] = ()) -> tuple[int, ...]:
        outstanding = set(self._failure_affected) | set(additional) | set(self.tracker.fail_all())
        self._failure_affected = tuple(sorted(outstanding))
        self._failed = True
        self._condition.notify_all()
        return self._failure_affected

    def feature(self, report_id: int) -> bytes:
        with self._condition:
            if self._failed or self._closed:
                raise TransportError("simulator session is unavailable")
            try:
                return self.connection.feature(report_id)
            except TransportError:
                self._fail()
                raise

    def execute(self, report_id: int, make_request: Callable[[int], _Request]) -> object:
        with self._condition:
            if self._failed or self._closed:
                raise TransportError("simulator session is unavailable")
            frames = self.tracker.start(report_id, make_request)
            deadline = monotonic() + 2.0
            try:
                for frame in frames:
                    self.connection.write(frame)
                while True:
                    if report_id in self._results:
                        return self._results.pop(report_id)
                    if report_id in self._channel_errors:
                        raise self._channel_errors.pop(report_id)
                    if self._failed or self._closed:
                        raise CompletionUnknownError("simulator session failed; completion is unknown")
                    if monotonic() >= deadline:
                        self.tracker.fail_channel(report_id)
                        error = _ChannelInvalidated("simulator response timed out; completion is unknown")
                        error.affected_report_ids = (report_id,)
                        raise error
                    report = self.connection.read(timeout=min(1.0, deadline - monotonic()))
                    if report is not None:
                        try:
                            completed = self.tracker.feed(report)
                        except TransportError as exc:
                            if not report or report[0] not in self._report_ids:
                                raise
                            failed_id = report[0]
                            if isinstance(exc, CompletionUnknownError):
                                error = _ChannelInvalidated(
                                    "invalid simulator response; completion is unknown"
                                )
                                error.affected_report_ids = (failed_id,)
                                error.__cause__ = exc
                                self._channel_errors[failed_id] = error
                                self._condition.notify_all()
                            else:
                                _logger.warning(
                                    "Unsolicited simulator Input on channel 0x%02x", failed_id
                                )
                            continue
                        if completed is not None:
                            completed_id, result = completed
                            self._results[completed_id] = result
                            self._condition.notify_all()
                    else:
                        self._condition.wait(timeout=min(0.01, max(0, deadline - monotonic())))
            except _ChannelInvalidated:
                raise
            except BaseException as exc:
                previous = exc.affected_report_ids if isinstance(exc, CompletionUnknownError) else ()
                affected = self._fail(previous)
                if not isinstance(exc, Exception):
                    raise
                if isinstance(exc, CompletionUnknownError):
                    exc.affected_report_ids = affected
                    raise
                session_error = CompletionUnknownError(
                    "simulator request failed; completion is unknown"
                )
                session_error.affected_report_ids = affected
                raise session_error from exc

    def confirm(self, report_id: int, verify: Callable[[], object]) -> None:
        with self._condition:
            if self._failed or self._closed:
                raise TransportError("simulator session is unavailable")
            try:
                self.tracker.confirm_info(report_id, verify)
            except SessionMismatchError as exc:
                exc.affected_report_ids = self._fail(exc.affected_report_ids)
                raise
            except ValueError as exc:
                self.tracker.fail_channel(report_id)
                raise TransportError("invalid simulator post-command INFO") from exc
            except Exception:
                self.tracker.fail_channel(report_id)
                raise

    def invalidate(self, report_id: int) -> None:
        with self._condition:
            if self.tracker.fail_channel(report_id):
                error = _ChannelInvalidated("simulator channel invalidated; completion is unknown")
                error.affected_report_ids = (report_id,)
                self._channel_errors[report_id] = error
            self._condition.notify_all()

    def invalidate_all(self) -> tuple[int, ...]:
        with self._condition:
            return self._fail()

    def close(self) -> None:
        with self._condition:
            if not self._closed:
                self._closed = True
                self._fail()
                self.connection.close()
