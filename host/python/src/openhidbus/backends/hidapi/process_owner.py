# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Subprocess entry point for the HIDAPI process owner."""

from __future__ import annotations

import os
import sys
from contextlib import suppress
from importlib import import_module
from typing import Any, BinaryIO, cast

from openhidbus.backends.hidapi.frame import read_frame, write_frame


def _read(stream: BinaryIO) -> tuple[str, object] | None:
    value = read_frame(stream)
    if value is None:
        return None
    if not isinstance(value, tuple) or len(value) != 2:
        raise ValueError("invalid HID owner request")
    operation, argument = value
    if not isinstance(operation, str):
        raise ValueError("invalid HID owner operation")
    return operation, argument


def _write(stream: BinaryIO, value: tuple[object, ...]) -> None:
    write_frame(stream, value)


def _safe_args(exc: BaseException) -> tuple[object, ...]:
    """Return exception arguments that the parent can always unpickle."""
    return tuple(
        arg if isinstance(arg, (str, int, float, bytes, bool, type(None))) else str(arg)
        for arg in exc.args
    )


_ENUMERATED_FIELDS = ("path", "usage_page", "usage", "bus_type", "interface_number")


def _perform(module: Any, device: Any, operation: object, argument: object) -> object:
    if operation == "enumerate":
        vendor_id, product_id = cast(tuple[int, int], argument)
        return [
            {field: entry[field] for field in _ENUMERATED_FIELDS if field in entry}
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


# Exit status when the requested binding cannot be imported.
BINDING_UNAVAILABLE_EXIT = 3


def serve(module_name: str, source: BinaryIO, target: BinaryIO) -> int:
    try:
        module = import_module(module_name)
    except ImportError as exc:
        print(f"cannot load the {module_name} HID binding: {exc}", file=sys.stderr)
        return BINDING_UNAVAILABLE_EXIT
    if not all(callable(getattr(module, name, None)) for name in ("device", "enumerate")):
        # For example, the unrelated "hid" package on PyPI uses the same module name.
        print(
            f"the {module_name} module is not the hidapi binding; "
            "uninstall the package that provides it",
            file=sys.stderr,
        )
        return BINDING_UNAVAILABLE_EXIT
    device = module.device()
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


def main() -> int:
    module_name = sys.argv[1] if len(sys.argv) == 2 else "hid"
    # Keep the protocol on a private descriptor so text that the HID module
    # writes to standard output goes to the diagnostic log instead.
    sys.stdout.flush()
    target = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    return serve(module_name, sys.stdin.buffer, target)


if __name__ == "__main__":
    raise SystemExit(main())
