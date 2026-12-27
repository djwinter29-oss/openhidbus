"""Bounded JSON Lines connection to the separately run simulator."""

import json
import socket
from threading import Lock
from time import monotonic
from typing import Any

from ...errors import TransportError


class Connection:
    def __init__(self, port: int) -> None:
        if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
            raise ValueError("simulator port must be between 1 and 65535")
        try:
            self._socket = socket.create_connection(("127.0.0.1", port), timeout=1.0)
        except OSError as exc:
            raise TransportError("cannot connect to simulator") from exc
        self._socket.settimeout(1.0)
        self._buffer = bytearray()
        self._lock = Lock()

    def call(self, request: dict[str, object], timeout: float = 1.0) -> dict[str, Any]:
        with self._lock:
            try:
                deadline = monotonic() + timeout
                self._socket.settimeout(timeout)
                self._socket.sendall(json.dumps(request, separators=(",", ":")).encode() + b"\n")
                while b"\n" not in self._buffer:
                    time_left = deadline - monotonic()
                    if time_left <= 0:
                        raise TransportError("simulator communication timed out")
                    self._socket.settimeout(time_left)
                    chunk = self._socket.recv(1024)
                    if not chunk:
                        raise TransportError("simulator disconnected")
                    self._buffer.extend(chunk)
                    if len(self._buffer) > 1024:
                        raise TransportError("simulator response is too long")
                line, _, remaining = self._buffer.partition(b"\n")
                self._buffer = bytearray(remaining)
                response = json.loads(line)
                if not isinstance(response, dict):
                    raise TransportError("invalid simulator response")
                if "error" in response:
                    raise TransportError("simulator rejected request")
                return response
            except (OSError, ValueError) as exc:
                raise TransportError("simulator communication failed") from exc

    def feature(self, report_id: int) -> bytes:
        response = self.call({"op": "feature", "id": report_id})
        return self._report(response)

    def write(self, report: bytes) -> None:
        response = self.call({"op": "write", "report": report.hex()})
        if response != {"ok": True}:
            raise TransportError("invalid simulator write response")

    def read(self, timeout: float = 1.0) -> bytes | None:
        response = self.call({"op": "read"}, timeout)
        if response == {"report": None}:
            return None
        return self._report(response)

    @staticmethod
    def _report(response: dict[str, Any]) -> bytes:
        encoded = response.get("report")
        if set(response) != {"report"} or not isinstance(encoded, str) or len(encoded) != 128:
            raise TransportError("invalid simulator report")
        try:
            report = bytes.fromhex(encoded)
        except ValueError as exc:
            raise TransportError("invalid simulator report encoding") from exc
        if len(report) != 64:
            raise TransportError("invalid simulator report length")
        return report

    def close(self) -> None:
        try:
            self._socket.close()
        except OSError as exc:
            raise TransportError("failed to close simulator connection") from exc
