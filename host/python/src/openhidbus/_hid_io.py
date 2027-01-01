# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
# Copyright (c) 2027 Ji Dong

"""Bounded caller waits around potentially blocking native HID calls."""

from __future__ import annotations

import logging
import queue
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from threading import TIMEOUT_MAX, BoundedSemaphore, Condition, Event, Lock, Thread
from time import monotonic
from typing import Generic, TypeVar, cast

from openhidbus.errors import InvalidFeatureReportError, TransportError
from openhidbus.hid_transport import _HidDevice as HidDevice
from openhidbus.ohbp.codec import normalize_report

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
