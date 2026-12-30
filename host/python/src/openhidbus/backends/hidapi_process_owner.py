# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Subprocess entry point for the HIDAPI process owner."""

from __future__ import annotations

import pickle
import sys
from contextlib import suppress
from importlib import import_module
from typing import Any, BinaryIO, cast


def _read(stream: BinaryIO) -> tuple[str, object] | None:
    size = stream.read(4)
    if not size:
        return None
    if len(size) != 4:
        raise OSError("truncated HID owner request")
    length = int.from_bytes(size, "little")
    payload = stream.read(length)
    if len(payload) != length:
        raise OSError("truncated HID owner request")
    value = pickle.loads(payload)
    if not isinstance(value, tuple) or len(value) != 2:
        raise ValueError("invalid HID owner request")
    operation, argument = value
    if not isinstance(operation, str):
        raise ValueError("invalid HID owner operation")
    return operation, argument


def _write(stream: BinaryIO, value: tuple[object, ...]) -> None:
    payload = pickle.dumps(value, protocol=5)
    stream.write(len(payload).to_bytes(4, "little"))
    stream.write(payload)
    stream.flush()


def _safe_args(exc: BaseException) -> tuple[object, ...]:
    """Return exception arguments that the parent can always unpickle."""
    return tuple(
        arg if isinstance(arg, (str, int, float, bytes, bool, type(None))) else str(arg)
        for arg in exc.args
    )


_ENUMERATED_FIELDS = ("path", "usage_page", "usage")


def _perform(module: Any, device: Any, operation: object, argument: object) -> object:
    if operation == "enumerate":
        vendor_id, product_id = cast(tuple[int, int], argument)
        return [
            {field: entry.get(field) for field in _ENUMERATED_FIELDS}
            for entry in module.enumerate(vendor_id, product_id)
        ]
    if operation == "open_path":
        device.open_path(argument)
        return None
    if operation == "get_report_descriptor":
        return list(device.get_report_descriptor())
    if operation == "get_feature_report":
        report_id, length = cast(tuple[int, int], argument)
        return list(device.get_feature_report(report_id, length))
    if operation == "send_feature_report":
        return device.send_feature_report(argument)
    if operation == "write":
        return device.write(argument)
    if operation == "read":
        length, timeout_ms = cast(tuple[int, int], argument)
        return list(device.read(length, timeout_ms))
    if operation == "close":
        device.close()
        return None
    raise ValueError(f"unsupported HID process operation: {operation}")


def main() -> int:
    module_name = sys.argv[1] if len(sys.argv) == 2 else "hid"
    module = import_module(module_name)
    device = module.device()
    source = sys.stdin.buffer
    target = sys.stdout.buffer
    try:
        while True:
            request = _read(source)
            if request is None:
                return 0
            operation, argument = request
            try:
                result = _perform(module, device, operation, argument)
            except BaseException as exc:
                _write(target, ("error", exc.__class__.__name__, _safe_args(exc)))
                if operation == "close":
                    return 1
            else:
                _write(target, ("ok", result))
                if operation == "close":
                    return 0
    finally:
        with suppress(OSError):
            target.flush()


if __name__ == "__main__":
    raise SystemExit(main())
