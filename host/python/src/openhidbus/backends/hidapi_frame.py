# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Bounded frames between the host and the HIDAPI process owner.

A frame is a 4-byte little-endian length followed by UTF-8 JSON. Bytes and
tuples are tagged so that both survive the round trip. Nothing is evaluated
on decode, and a frame larger than ``MAX_FRAME`` is rejected before its
payload is read.
"""

from __future__ import annotations

import json
from typing import IO

MAX_FRAME = 1 << 20


class FrameError(OSError):
    """A frame was truncated, oversized or not valid."""


def _encode(value: object) -> object:
    if isinstance(value, (bytes, bytearray)):
        return {"b": bytes(value).hex()}
    if isinstance(value, tuple):
        return {"t": [_encode(item) for item in value]}
    if isinstance(value, list):
        return [_encode(item) for item in value]
    if isinstance(value, dict):
        return {"d": {str(key): _encode(item) for key, item in value.items()}}
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError(f"cannot frame {type(value).__name__}")


def _decode(value: object) -> object:
    if isinstance(value, list):
        return [_decode(item) for item in value]
    if isinstance(value, dict):
        if len(value) != 1:
            raise FrameError("invalid frame value")
        ((tag, item),) = value.items()
        if tag == "b" and isinstance(item, str):
            try:
                return bytes.fromhex(item)
            except ValueError as exc:
                raise FrameError("invalid frame bytes") from exc
        if tag == "t" and isinstance(item, list):
            return tuple(_decode(entry) for entry in item)
        if tag == "d" and isinstance(item, dict):
            return {key: _decode(entry) for key, entry in item.items()}
        raise FrameError("invalid frame value")
    return value


def write_frame(stream: IO[bytes], value: object) -> None:
    payload = json.dumps(_encode(value), separators=(",", ":")).encode()
    if len(payload) > MAX_FRAME:
        raise FrameError(f"frame of {len(payload)} bytes exceeds {MAX_FRAME}")
    stream.write(len(payload).to_bytes(4, "little") + payload)
    stream.flush()


def read_frame(stream: IO[bytes]) -> object | None:
    """Return the next value, or None at a clean end of stream."""
    size = stream.read(4)
    if not size:
        return None
    if len(size) != 4:
        raise FrameError("truncated frame length")
    length = int.from_bytes(size, "little")
    if length > MAX_FRAME:
        raise FrameError(f"frame of {length} bytes exceeds {MAX_FRAME}")
    payload = stream.read(length)
    if len(payload) != length:
        raise FrameError("truncated frame")
    try:
        return _decode(json.loads(payload))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise FrameError("invalid frame") from exc
