"""Loopback-only JSON Lines server exposing canonical simulated HID reports."""

import argparse
import json
import socketserver
from threading import BoundedSemaphore

from adapter import Adapter

_LIMIT = 1024


class Handler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        self.connection.settimeout(300)
        adapter = Adapter()
        while True:
            try:
                line = self.rfile.readline(_LIMIT + 1)
            except TimeoutError:
                return
            if not line:
                return
            if len(line) > _LIMIT or not line.endswith(b"\n"):
                return
            try:
                request = json.loads(line)
                if not isinstance(request, dict):
                    raise ValueError("request must be an object")
                operation = request.get("op")
                if operation == "feature" and set(request) == {"op", "id"}:
                    report_id = request["id"]
                    if not isinstance(report_id, int) or isinstance(report_id, bool):
                        raise ValueError("invalid feature ID")
                    response = {"report": adapter.feature(report_id).hex()}
                elif operation == "write" and set(request) == {"op", "report"}:
                    encoded = request["report"]
                    if not isinstance(encoded, str) or len(encoded) != 128:
                        raise ValueError("report must be 128 hexadecimal characters")
                    report = bytes.fromhex(encoded)
                    if len(report) != 64:
                        raise ValueError("report must be 64 bytes")
                    adapter.write(report)
                    response = {"ok": True}
                elif operation == "read" and set(request) == {"op"}:
                    response = {"report": adapter.input.popleft().hex() if adapter.input else None}
                else:
                    raise ValueError("invalid operation or fields")
            except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                response = {"error": str(exc)}
            self.wfile.write(json.dumps(response, separators=(",", ":")).encode() + b"\n")


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], handler: type[Handler]) -> None:
        self._slots = BoundedSemaphore(16)
        super().__init__(address, handler)

    def verify_request(self, request: object, client_address: object) -> bool:
        return self._slots.acquire(blocking=False)

    def process_request(self, request: object, client_address: object) -> None:
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request: object, client_address: object) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0, help="loopback TCP port (0 selects one)")
    args = parser.parse_args()
    with Server(("127.0.0.1", args.port), Handler) as server:
        print(json.dumps({"port": server.server_address[1]}), flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
