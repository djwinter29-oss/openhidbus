# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Process-isolated owner for native HIDAPI handles."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterable, Mapping
from contextlib import suppress
from pathlib import Path
from threading import Lock
from typing import IO, Any, cast

from openhidbus.backends.hidapi_frame import read_frame, write_frame
from openhidbus.backends.hidapi_process_owner import BINDING_UNAVAILABLE_EXIT
from openhidbus.errors import TransportError, UnsupportedOperationError, _pickle_state


def _import_root(module_name: str) -> str | None:
    """Return the sys.path entry from which this process would import a module."""
    try:
        spec = importlib.util.find_spec(module_name)
    except (ImportError, ValueError):
        return None
    if spec is None or not spec.has_location or spec.origin is None:
        return None
    depth = module_name.count(".") + (1 if spec.submodule_search_locations else 0)
    return str(Path(spec.origin).parents[depth])


def _owner_import_path(module_name: str, inherited: str | None) -> str:
    """Limit the owner's extra import path to openhidbus and the HID module."""
    entries: list[str] = []
    for root in (_import_root("openhidbus"), _import_root(module_name)):
        if root is not None and root not in entries:
            entries.append(root)
    if inherited:
        entries.append(inherited)
    return os.pathsep.join(entries)


class HidProcessError(TransportError):
    """An unexpected error reported by the isolated HIDAPI owner."""

    def __init__(self, operation: str, remote_type: str, remote_args: object) -> None:
        self.operation = operation
        self.remote_type = remote_type
        self.remote_args = remote_args
        super().__init__(f"HID process operation {operation!r} failed in {remote_type}")

    def __reduce__(self) -> tuple[object, ...]:
        return (
            type(self),
            (self.operation, self.remote_type, self.remote_args),
            _pickle_state(self),
        )


class HidProcessBusyError(TransportError):
    """A diagnostic was not sent because another owner call is still active."""


class HidProcessCleanupError(TransportError):
    """The HID owner has not finished cleanup and the host may retry close."""

    def __init__(
        self,
        process_id: int,
        close_error: BaseException | None = None,
    ) -> None:
        self.process_id = process_id
        self.close_error = close_error
        self.retryable = True
        super().__init__(
            f"HID process cleanup is still pending (owner PID {process_id}); "
            "close() may be retried, but the handle's final state is not confirmed"
        )

    def __reduce__(self) -> tuple[object, ...]:
        return (
            type(self),
            (self.process_id, self.close_error),
            _pickle_state(self),
        )


class ProcessHidDevice:
    """HIDAPI-compatible proxy whose native calls cannot hold the host GIL."""

    def __init__(self, module_name: str = "hid") -> None:
        self._request_lock = Lock()
        environment = os.environ.copy()
        environment["PYTHONPATH"] = _owner_import_path(module_name, environment.get("PYTHONPATH"))
        # Lives as long as the owner process; closed in close().
        self._stderr = tempfile.TemporaryFile()  # noqa: SIM115
        # A separate session or process group keeps a terminal Ctrl-C away
        # from the owner, so the host can still close the HID handle.
        isolation: dict[str, Any]
        if sys.platform == "win32":
            isolation = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
        else:
            isolation = {"start_new_session": True}
        self._process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "openhidbus.backends.hidapi_process_owner",
                module_name,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._stderr,
            env=environment,
            **isolation,
        )
        if self._process.stdin is None or self._process.stdout is None:
            self._process.kill()
            self._stderr.close()
            raise OSError("failed to create HID owner process pipes")
        self._stdin: IO[bytes] = self._process.stdin
        self._stdout: IO[bytes] = self._process.stdout
        self._closed = False
        self._close_started = False
        self._close_requested = False
        self._close_error: BaseException | None = None

    @property
    def supports_output_input_initiation_ordering(self) -> bool:
        return False

    @property
    def supports_clean_traffic_boundary(self) -> bool:
        return False

    @property
    def closed(self) -> bool:
        """Whether the owner exited and its local resources were released."""
        return self._closed

    @property
    def close_pending(self) -> bool:
        """Whether cleanup was started without a confirmed completed close."""
        return self._close_started and not self._closed

    def enumerate(self, vendor_id: int = 0, product_id: int = 0) -> list[Mapping[str, object]]:
        result = self._call("enumerate", (vendor_id, product_id))
        if not isinstance(result, list) or not all(isinstance(entry, dict) for entry in result):
            raise OSError("invalid HID enumeration response")
        return cast(list[Mapping[str, object]], result)

    def open_path(self, path: bytes) -> None:
        self._call("open_path", path)

    def get_report_descriptor(self) -> Iterable[int]:
        result = self._call("get_report_descriptor", None)
        if not isinstance(result, list):
            raise OSError("invalid HID report-descriptor response")
        return result

    def get_feature_report(self, report_num: int, max_length: int) -> Iterable[int]:
        result = self._call("get_feature_report", (report_num, max_length))
        return self._feature_report_result(result)

    def get_feature_report_if_idle(self, report_num: int, max_length: int) -> Iterable[int]:
        if not self._request_lock.acquire(blocking=False):
            raise HidProcessBusyError(
                "diagnostic INFO was not attempted because an earlier "
                "HIDAPI call still owns the process channel"
            )
        try:
            result = self._call_locked("get_feature_report", (report_num, max_length))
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
                if self._close_error is not None:
                    raise self._close_error
                return
            self._close_started = True
            # An owner that has already exited has no handle left to close.
            if not self._close_requested and self._process.poll() is None:
                try:
                    self._call_locked("close", None)
                except BaseException as exc:
                    self._close_error = exc
                else:
                    self._close_error = None
            try:
                self._process.wait(timeout=1)
            except subprocess.TimeoutExpired as exc:
                error = HidProcessCleanupError(self._process.pid, self._close_error)
                cause = self._close_error if self._close_error is not None else exc
                raise error from cause
            self._closed = True
            with suppress(OSError):
                self._stdin.close()
            self._stdout.close()
            self._stderr.close()
            if self._close_error is not None:
                raise self._close_error

    def _call(self, operation: str, argument: object) -> Any:
        with self._request_lock:
            return self._call_locked(operation, argument)

    def _call_locked(self, operation: str, argument: object) -> Any:
        if operation != "close" and (self._closed or self._close_started):
            raise OSError("HID process owner is closed")
        try:
            self._write_request(operation, argument)
            response = self._read_response()
        except (BrokenPipeError, EOFError, OSError) as exc:
            diagnostic = self._owner_diagnostic()
            if self._process.returncode == BINDING_UNAVAILABLE_EXIT:
                raise UnsupportedOperationError(
                    "HID access requires a working hidapi binding; check openhidbus installation"
                    + diagnostic
                ) from exc
            raise OSError("HID process owner is unavailable" + diagnostic) from exc
        if not isinstance(response, tuple) or not response or response[0] not in {"ok", "error"}:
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
            if name == "AttributeError":
                raise AttributeError(*cast(tuple[object, ...], args))
            raise HidProcessError(operation, name, cast(tuple[object, ...], args))
        raise OSError("invalid HID process status")

    def _owner_diagnostic(self) -> str:
        """Return the owner's last stderr line, such as an import failure."""
        try:
            self._process.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            return ""
        try:
            self._stderr.seek(0)
            lines = self._stderr.read().decode("utf-8", "replace").splitlines()
        except (OSError, ValueError):
            return ""
        last = next((line.strip() for line in reversed(lines) if line.strip()), "")
        return f": {last[:200]}" if last else ""

    def _write_request(self, operation: str, argument: object) -> None:
        write_frame(self._stdin, (operation, argument))
        if operation == "close":
            self._close_requested = True

    def _read_response(self) -> tuple[object, ...]:
        value = read_frame(self._stdout)
        if value is None:
            raise OSError("HID process ended without a response")
        if not isinstance(value, tuple):
            raise OSError("invalid HID process response")
        return value
