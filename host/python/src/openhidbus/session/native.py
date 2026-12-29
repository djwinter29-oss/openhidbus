# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Bounded caller waits around potentially blocking native HID calls."""

from __future__ import annotations

import queue
from collections.abc import Callable
from dataclasses import dataclass
from threading import Event, Lock, Thread
from time import monotonic
from typing import Generic, TypeVar, cast

from openhidbus.errors import TransportError

_Result = TypeVar("_Result")
_STOP = object()


@dataclass
class _Call(Generic[_Result]):
    action: Callable[[], _Result]
    completed: Event
    result: _Result | None = None
    error: BaseException | None = None


class NativeCallWorker:
    """One reserved worker that never queues behind a call that timed out."""

    def __init__(self, name: str) -> None:
        self._name = name
        self._calls: queue.Queue[_Call[object] | object] = queue.Queue(maxsize=2)
        self._lock = Lock()
        self._closed = False
        self._busy = False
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
                raise TransportError(
                    f"an earlier {self._name} call is still blocked; "
                    "the HID handle is retained"
                )
            self._busy = True
            self._idle.clear()
        self._calls.put_nowait(call)
        while not call.completed.is_set():
            wait = remaining() if remaining is not None else deadline - monotonic()
            if wait <= 0:
                raise TimeoutError(
                    f"{self._name} call exceeded its deadline; "
                    "the call and HID handle are retained"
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
                    self._busy = False
                    self._idle.set()
                call.completed.set()


class NativeCallGroup:
    """Bounded parallel capacity with independent workers and no queueing."""

    def __init__(self, name: str, count: int) -> None:
        self._workers = tuple(
            NativeCallWorker(f"{name}-{index + 1}") for index in range(count)
        )
        self._lock = Lock()
        self._next = 0

    def invoke(
        self,
        action: Callable[[], _Result],
        timeout: float,
        *,
        remaining: Callable[[], float] | None = None,
    ) -> _Result:
        with self._lock:
            start = self._next
            self._next = (self._next + 1) % len(self._workers)
        for offset in range(len(self._workers)):
            worker = self._workers[(start + offset) % len(self._workers)]
            try:
                return worker.invoke(action, timeout, remaining=remaining)
            except TransportError as exc:
                if "still blocked" not in str(exc):
                    raise
        raise TransportError(
            "all reserved management workers are blocked; the HID handle is retained"
        )

    def close(self) -> None:
        for worker in self._workers:
            worker.close()

    def wait_idle(self, timeout: float | None) -> bool:
        deadline = None if timeout is None else monotonic() + timeout
        for worker in self._workers:
            left = None if deadline is None else max(0.0, deadline - monotonic())
            if not worker.wait_idle(left):
                return False
        return True


class NativeCallPool:
    """Independent native-capacity for Output, Input and Feature operations."""

    def __init__(self) -> None:
        self.output = NativeCallWorker("openhidbus-hid-output")
        self.input = NativeCallWorker("openhidbus-hid-input")
        self.management = NativeCallGroup("openhidbus-hid-management", 3)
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
