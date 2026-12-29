# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Process-isolated owner for native HIDAPI handles."""

from __future__ import annotations

import multiprocessing
from collections.abc import Iterable
from importlib import import_module
from multiprocessing.connection import Connection
from threading import Lock
from typing import Any


def _hid_process(module_name: str, connection: Connection) -> None:
    device = import_module(module_name).device()
    try:
        while True:
            try:
                operation, argument = connection.recv()
            except EOFError:
                return
            try:
                if operation == "open_path":
                    device.open_path(argument)
                    result: Any = None
                elif operation == "get_report_descriptor":
                    result = list(device.get_report_descriptor())
                elif operation == "get_feature_report":
                    report_id, length = argument
                    result = list(device.get_feature_report(report_id, length))
                elif operation == "send_feature_report":
                    result = device.send_feature_report(argument)
                elif operation == "write":
                    result = device.write(argument)
                elif operation == "read":
                    length, timeout_ms = argument
                    result = list(device.read(length, timeout_ms))
                elif operation == "close":
                    device.close()
                    result = None
                else:
                    raise ValueError(f"unsupported HID process operation: {operation}")
            except BaseException as exc:
                connection.send(("error", exc.__class__.__name__, exc.args))
                if operation == "close":
                    return
            else:
                connection.send(("ok", result))
                if operation == "close":
                    return
    finally:
        connection.close()


class ProcessHidDevice:
    """HIDAPI-compatible proxy whose native calls cannot hold the host GIL."""

    def __init__(self, module_name: str = "hid") -> None:
        context = multiprocessing.get_context("spawn")
        self._connection, child_connection = context.Pipe()
        self._request_lock = Lock()
        self._process = context.Process(
            target=_hid_process,
            args=(module_name, child_connection),
            name="openhidbus-hidapi-owner",
        )
        self._process.start()
        child_connection.close()
        self._closed = False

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
            self._closed = True
        try:
            self._call_locked("close", None)
        finally:
            self._process.join(1)
            if not self._process.is_alive():
                self._connection.close()

    def _call(self, operation: str, argument: object) -> Any:
        with self._request_lock:
            return self._call_locked(operation, argument)

    def _call_locked(self, operation: str, argument: object) -> Any:
        if operation != "close" and self._closed:
            raise OSError("HID process owner is closed")
        try:
            self._connection.send((operation, argument))
            response = self._connection.recv()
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
            error_type = OSError if name in {"OSError", "IOError"} else ValueError
            raise error_type(*args)
        raise OSError("invalid HID process status")
