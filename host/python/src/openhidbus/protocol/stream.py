"""Shared OHBP channel-stream message header."""

import struct
from dataclasses import dataclass

from ..errors import TransportError

_HEADER = struct.Struct("<HBBHHH")


@dataclass(frozen=True)
class StreamHeader:
    """The common 10-byte header of a complete channel-stream message.

    Command codecs validate the command-specific payload and count semantics.
    """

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
