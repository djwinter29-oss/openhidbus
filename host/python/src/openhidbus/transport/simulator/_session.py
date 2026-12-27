"""Request correlation and shared Input demultiplexing for the simulator."""

from collections.abc import Callable
from threading import Condition, RLock
from time import monotonic

from ...errors import CompletionUnknownError, SessionMismatchError, TransportError
from .._requests import _Request, _RequestTracker
from ._connection import Connection


class Session:
    def __init__(self, connection: Connection, channels: dict[int, tuple[int, int]]) -> None:
        self.connection = connection
        self.tracker = _RequestTracker(channels)
        self._condition = Condition(RLock())
        self._results: dict[int, object] = {}
        self._failed = False
        self._closed = False

    def _fail(self) -> tuple[int, ...]:
        outstanding = self.tracker.fail_all()
        self._failed = True
        self._condition.notify_all()
        return outstanding

    def feature(self, report_id: int) -> bytes:
        with self._condition:
            if self._failed or self._closed:
                raise TransportError("simulator session is unavailable")
            return self.connection.feature(report_id)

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
                    if self._failed or self._closed:
                        raise CompletionUnknownError("simulator session failed; completion is unknown")
                    if monotonic() >= deadline:
                        raise CompletionUnknownError("simulator response timed out; completion is unknown")
                    report = self.connection.read(timeout=min(1.0, deadline - monotonic()))
                    if report is not None:
                        try:
                            completed = self.tracker.feed(report)
                        except CompletionUnknownError as exc:
                            if report and report[0] in (0x21, 0x41):
                                exc.affected_report_ids = tuple(
                                    sorted(set(exc.affected_report_ids) | {report[0]})
                                )
                            raise
                        if completed is not None:
                            completed_id, result = completed
                            self._results[completed_id] = result
                            self._condition.notify_all()
                    else:
                        self._condition.wait(timeout=min(0.01, max(0, deadline - monotonic())))
            except BaseException as exc:
                affected = self._fail()
                if not isinstance(exc, Exception):
                    raise
                if isinstance(exc, CompletionUnknownError):
                    exc.affected_report_ids = tuple(sorted(set(exc.affected_report_ids) | set(affected)))
                    raise
                error = CompletionUnknownError("simulator request failed; completion is unknown")
                error.affected_report_ids = affected
                raise error from exc

    def confirm(self, report_id: int, verify: Callable[[], object]) -> None:
        with self._condition:
            if self._failed or self._closed:
                raise TransportError("simulator session is unavailable")
            try:
                self.tracker.confirm_info(report_id, verify)
            except SessionMismatchError:
                self._fail()
                raise
            except Exception:
                self.tracker.fail_channel(report_id)
                raise

    def invalidate(self, report_id: int) -> None:
        with self._condition:
            self.tracker.fail_channel(report_id)
            self._condition.notify_all()

    def invalidate_all(self) -> None:
        with self._condition:
            self._fail()

    def close(self) -> None:
        with self._condition:
            if not self._closed:
                self._closed = True
                self._fail()
                self.connection.close()
