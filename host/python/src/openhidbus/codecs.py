# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Pure identity, HID framing, and channel-stream codecs."""

import struct
from dataclasses import dataclass
from enum import IntEnum

from openhidbus.errors import OpenHidBusError, TransportError

_HEADER = struct.Struct("<HBBHHH")


@dataclass(frozen=True)
class StreamHeader:
    """The common 10-byte header of a complete channel-stream message."""

    seq: int
    cmd: int
    status: int
    write_count: int
    read_count: int
    target: int

    def __post_init__(self) -> None:
        values = (
            (self.seq, 1, 0xFFFF, "sequence"),
            (self.cmd, 0, 0xFF, "command"),
            (self.status, 0, 0xFF, "status"),
            (self.write_count, 0, 0xFFFF, "write count"),
            (self.read_count, 0, 0xFFFF, "read count"),
            (self.target, 0, 0xFFFF, "target"),
        )
        for value, minimum, maximum, name in values:
            if (
                not isinstance(value, int)
                or isinstance(value, bool)
                or not minimum <= value <= maximum
            ):
                raise ValueError(f"invalid stream {name}")

    def encode(self) -> bytes:
        """Return the common header in little-endian wire order."""
        return _HEADER.pack(
            self.seq,
            self.cmd,
            self.status,
            self.write_count,
            self.read_count,
            self.target,
        )

    @classmethod
    def decode(cls, message: bytes) -> "StreamHeader":
        """Read a common header; command codecs validate the remaining bytes."""
        if not isinstance(message, bytes) or len(message) < _HEADER.size:
            raise TransportError("short or invalid stream message")
        try:
            return cls(*_HEADER.unpack_from(message))
        except ValueError as exc:
            raise TransportError("invalid stream message header") from exc


def _control_response(
    message: bytes, seq: int, command: int, success_length: int,
    statuses: frozenset[int],
) -> tuple[int, bytes]:
    """Validate a channel control response and return status and payload."""
    header = StreamHeader.decode(message)
    if (
        header.seq != seq
        or header.cmd != command
        or header.target != 0
        or header.write_count
        or header.read_count
        or header.status not in statuses
    ):
        raise TransportError("invalid control response header")
    expected_length = 10 + success_length if header.status == 0 else 10
    if len(message) != expected_length:
        raise TransportError("invalid control response length")
    return header.status, message[10:]


def _name(raw: bytes) -> str | None:
    name, separator, padding = raw.partition(b"\x00")
    if (separator and any(padding)) or any(not 0x20 <= c <= 0x7E for c in name):
        return None
    return name.decode("ascii") or None


@dataclass(frozen=True)
class DeviceIdentity:
    """Fields from one validated canonical 64-byte Device Identity report."""

    mcu_name: str | None
    board_name: str | None
    firmware_version: tuple[int, int, int] | None
    i2c_count: int
    spi_count: int
    session_id: int

    @classmethod
    def from_report(cls, report: bytes) -> "DeviceIdentity":
        if len(report) != 64 or report[0] != 0x01:
            raise ValueError("invalid Device Identity report length or ID")
        if report[1:5] != b"OHB1":
            raise ValueError("invalid Device Identity signature")
        if report[5] != 1:
            raise ValueError("unsupported OHBP version")
        session_id = int.from_bytes(report[6:8], "little")
        if not session_id:
            raise ValueError("invalid Device Identity session ID")
        i2c_count, spi_count = report[27], report[28]
        if i2c_count > 16 or spi_count > 16 or not (i2c_count or spi_count):
            raise ValueError("invalid channel counts")
        if any(report[29:]):
            raise ValueError("nonzero reserved Device Identity fields")
        version = (report[24], report[25], report[26])
        return cls(
            _name(report[16:24]),
            _name(report[8:16]),
            version if any(version) else None,
            i2c_count,
            spi_count,
            session_id,
        )

    def i2c_report_ids(self) -> tuple[tuple[int, int], ...]:
        """Return INFO and data report ID pairs, in channel order."""
        return tuple((0x20 + 2 * i, 0x21 + 2 * i) for i in range(self.i2c_count))

    def spi_report_ids(self) -> tuple[tuple[int, int], ...]:
        """Return INFO and data report ID pairs, in channel order."""
        return tuple((0x40 + 2 * i, 0x41 + 2 * i) for i in range(self.spi_count))


class SystemStatus(IntEnum):
    """Validated read status from the System Reset Feature report."""

    READY = 0
    REBOOTING = 1

    @classmethod
    def from_report(cls, report: bytes) -> "SystemStatus":
        if (
            len(report) != 64 or report[0] != 0x02
            or report[1] not in (0, 1) or any(report[2:])
        ):
            raise TransportError("invalid System Reset Feature report")
        return cls(report[1])


def _validate_reset_ready(report: bytes) -> None:
    if SystemStatus.from_report(report) is SystemStatus.REBOOTING:
        raise OpenHidBusError("adapter is rebooting; wait for it to return before using it")


def _data_id(report_id: int) -> None:
    if not isinstance(report_id, int) or isinstance(report_id, bool) or not (
        (0x21 <= report_id <= 0x3F or 0x41 <= report_id <= 0x5F)
        and report_id % 2 == 1
    ):
        raise ValueError("invalid channel data report ID")


def _maximum(max_message_size: int) -> None:
    if (
        not isinstance(max_message_size, int)
        or isinstance(max_message_size, bool)
        or not 14 <= max_message_size <= 1022
    ):
        raise ValueError("invalid maximum message size")


def normalize_report(data: bytes, report_id: int) -> bytes:
    """Normalize a backend's 63-byte payload or 64-byte canonical report."""
    if (
        not isinstance(report_id, int)
        or isinstance(report_id, bool)
        or not 1 <= report_id <= 255
    ):
        raise ValueError("invalid report ID")
    if len(data) == 63:
        return bytes([report_id]) + data
    if len(data) == 64 and data[0] == report_id:
        return data
    raise TransportError("invalid report length or ID")


def fragment_message(
    report_id: int, message: bytes, max_message_size: int
) -> tuple[bytes, ...]:
    """Encode a complete message into zero-padded 64-byte channel reports."""
    _data_id(report_id)
    _maximum(max_message_size)
    if not 10 <= len(message) <= max_message_size:
        raise ValueError("invalid message length")
    frames = []
    for index, offset in enumerate(range(0, len(message), 60)):
        fragment = message[offset:offset + 60]
        flags = (1 if offset == 0 else 0) | (
            2 if offset + len(fragment) == len(message) else 0
        )
        frames.append(
            (
                bytes([report_id, flags, index, len(fragment)]) + fragment
            ).ljust(64, b"\x00")
        )
    return tuple(frames)


class ResponseReassembler:
    """Reassemble one response on an advertised channel.

    On invalid input this object becomes permanently unusable. The owning
    session must treat the error as a transport failure.
    """

    def __init__(self, report_id: int, max_message_size: int):
        _data_id(report_id)
        _maximum(max_message_size)
        self._report_id = report_id
        self._maximum = max_message_size
        self._data = bytearray()
        self._next_index = 0
        self._failed = False
        self._done = False

    def feed(self, report: bytes) -> bytes | None:
        """Consume a canonical report and return a message once END arrives."""
        if self._failed or self._done:
            raise TransportError("response reassembler is no longer active")
        try:
            return self._feed(report)
        except TransportError:
            self._failed = True
            raise

    def _feed(self, report: bytes) -> bytes | None:
        if len(report) != 64 or report[0] != self._report_id:
            raise TransportError("invalid data report length or ID")
        flags, index, length = report[1:4]
        start, end = bool(flags & 1), bool(flags & 2)
        if flags & 0xFC or not 1 <= length <= 60 or (
            not end and length != 60
        ):
            raise TransportError("invalid frame flags or length")
        if index != self._next_index or start != (index == 0):
            raise TransportError("invalid frame sequence")
        total = len(self._data) + length
        if total > self._maximum or (total == self._maximum and not end):
            raise TransportError("response exceeds message limit")
        self._data.extend(report[4:4 + length])
        self._next_index += 1
        if end:
            if len(self._data) < 10:
                raise TransportError("response is shorter than its message header")
            self._done = True
            return bytes(self._data)
        return None
