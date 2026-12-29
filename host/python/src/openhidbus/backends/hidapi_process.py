# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Process-isolated owner for native HIDAPI handles."""

from __future__ import annotations

import os
import pickle
import subprocess
import sys
from collections.abc import Iterable
from threading import Lock
from typing import IO, Any, cast

from openhidbus.errors import TransportError


class HidProcessError(TransportError):
    """An unexpected error reported by the isolated HIDAPI owner."""

    def __init__(
        self, operation: str, remote_type: str, remote_args: object
    ) -> None:
        self.operation = operation
        self.remote_type = remote_type
        self.remote_args = remote_args
        super().__init__(
            f"HID process operation {operation!r} failed in {remote_type}"
        )


class HidProcessBusyError(TransportError):
    """A diagnostic was not sent because another owner call is still active."""


class ProcessHidDevice:
    """HIDAPI-compatible proxy whose native calls cannot hold the host GIL."""

    def __init__(self, module_name: str = "hid") -> None:
        self._request_lock = Lock()
        environment = os.environ.copy()
        current_path = [entry for entry in sys.path if entry]
        if environment.get("PYTHONPATH"):
            current_path.append(environment["PYTHONPATH"])
        environment["PYTHONPATH"] = os.pathsep.join(current_path)
        self._process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "openhidbus.backends.hidapi_process_owner",
                module_name,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=environment,
        )
        if self._process.stdin is None or self._process.stdout is None:
            self._process.kill()
            raise OSError("failed to create HID owner process pipes")
        self._stdin: IO[bytes] = self._process.stdin
        self._stdout: IO[bytes] = self._process.stdout
        self._closed = False
        self._close_started = False

    def open_path(self, path: bytes) -> None:
        self._call("open_path", path)

    def get_report_descriptor(self) -> Iterable[int]:
        result = self._call("get_report_descriptor", None)
        if not isinstance(result, list):
            raise OSError("invalid HID report-descriptor response")
        return result

    def get_feature_report(
        self, report_num: int, max_length: int
    ) -> Iterable[int]:
        result = self._call("get_feature_report", (report_num, max_length))
        return self._feature_report_result(result)

    def get_feature_report_if_idle(
        self, report_num: int, max_length: int
    ) -> Iterable[int]:
        if not self._request_lock.acquire(blocking=False):
            raise HidProcessBusyError(
                "diagnostic INFO was not attempted because an earlier "
                "HIDAPI call still owns the process channel"
            )
        try:
            result = self._call_locked(
                "get_feature_report", (report_num, max_length)
            )
        finally:
            self._request_lock.release()
        return self._feature_report_result(result)

    @staticmethod
    def _feature_report_result(result: object) -> Iterable[int]:
        if not isinstance(result, list):
            raise OSError("invalid HID Feature report response")
        return result

    def send_feature_report(self, data: bytes) -> int:
        result = self._call("send_feature_report", data)
        if not isinstance(result, int):
            raise OSError("invalid HID Feature write response")
        return result

    def write(self, data: bytes) -> int:
        result = self._call("write", data)
        if not isinstance(result, int):
            raise OSError("invalid HID Output response")
        return result

    def read(self, max_length: int, timeout_ms: int = 0) -> Iterable[int]:
        result = self._call("read", (max_length, timeout_ms))
        if not isinstance(result, list):
            raise OSError("invalid HID Input response")
        return result

    def close(self) -> None:
        with self._request_lock:
            if self._closed:
                return
            first_close = not self._close_started
            self._close_started = True
            close_error: BaseException | None = None
            if first_close:
                try:
                    self._call_locked("close", None)
                except BaseException as exc:
                    close_error = exc
            try:
                self._process.wait(timeout=1)
            except subprocess.TimeoutExpired as exc:
                pending = OSError("HID process cleanup is still pending")
                if close_error is not None:
                    pending.__cause__ = close_error
                else:
                    pending.__cause__ = exc
                raise pending
            self._closed = True
            try:
                self._stdin.close()
            except OSError:
                pass
            self._stdout.close()
            if close_error is not None:
                raise close_error

    def _call(self, operation: str, argument: object) -> Any:
        with self._request_lock:
            return self._call_locked(operation, argument)

    def _call_locked(self, operation: str, argument: object) -> Any:
        if (
            operation != "close"
            and (self._closed or self._close_started)
        ):
            raise OSError("HID process owner is closed")
        try:
            self._write_request(operation, argument)
            response = self._read_response()
        except (BrokenPipeError, EOFError, OSError) as exc:
            raise OSError("HID process owner is unavailable") from exc
        if (
            not isinstance(response, tuple)
            or not response
            or response[0] not in {"ok", "error"}
        ):
            raise OSError("invalid HID process response")
        status = response[0]
        if status == "ok":
            if len(response) != 2:
                raise OSError("invalid HID process result")
            return response[1]
        if status == "error" and len(response) == 3:
            name = response[1]
            args = response[2]
            if not isinstance(name, str) or not isinstance(args, tuple):
                raise OSError("invalid HID process error")
            if name in {"OSError", "IOError"}:
                raise OSError(*cast(tuple[object, ...], args))
            if name in {"ValueError", "TypeError"}:
                raise ValueError(*cast(tuple[object, ...], args))
            raise HidProcessError(operation, name, cast(tuple[object, ...], args))
        raise OSError("invalid HID process status")

    def _write_request(self, operation: str, argument: object) -> None:
        stream = self._stdin
        payload = pickle.dumps((operation, argument), protocol=5)
        stream.write(len(payload).to_bytes(4, "little"))
        stream.write(payload)
        stream.flush()

    def _read_response(self) -> tuple[object, ...]:
        stream = self._stdout
        size = stream.read(4)
        if len(size) != 4:
            raise OSError("HID process ended without a response")
        payload = stream.read(int.from_bytes(size, "little"))
        value = pickle.loads(payload)
        if not isinstance(value, tuple):
            raise OSError("invalid HID process response")
        return value
