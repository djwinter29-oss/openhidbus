"""Encode I²C requests and validate their correlated v1 responses."""

import struct
from dataclasses import dataclass

from ...errors import TransportError, UnsupportedOperationError
from ...i2c.capabilities import I2cCapabilities
from ...i2c.validation import _address

_REJECTED = frozenset((0x01, 0x04, 0x05, 0x06, 0x08, 0x09, 0x0A, 0x0B))
_EXECUTION_ERRORS = frozenset((0x10, 0x11, 0x12, 0x13, 0x14, 0x15))


@dataclass(frozen=True)
class I2cTransferResult:
    """Peer status, confirmed write count and reliable read bytes.

    A write count of 0xffff means the adapter could not determine progress.
    """

    status: int
    write_count: int
    read_data: bytes


@dataclass(frozen=True)
class I2cTransfer:
    """A validated I²C request and its response-correlation context."""

    seq: int
    address: int
    write: bytes
    read_length: int
    capabilities: I2cCapabilities

    def __post_init__(self) -> None:
        if not isinstance(self.seq, int) or isinstance(self.seq, bool) or not 1 <= self.seq <= 0xFFFF:
            raise ValueError("sequence must be between 1 and 65535")
        _address(self.address)
        if not isinstance(self.write, bytes):
            raise ValueError("write data must be bytes")
        if not isinstance(self.read_length, int) or isinstance(self.read_length, bool) or self.read_length < 0:
            raise ValueError("invalid read length")
        if len(self.write) > self.capabilities.max_write or self.read_length > self.capabilities.max_read:
            raise ValueError("transfer exceeds channel limits")
        if self.write and self.read_length and not self.capabilities.write_read:
            raise UnsupportedOperationError("combined write-read is not supported")
        if not self.write and not self.read_length and not self.capabilities.probe:
            raise UnsupportedOperationError("address probe is not supported")

    def encode(self) -> bytes:
        """Return the unframed request message."""
        return struct.pack(
            "<HBBHHH", self.seq, 0x20, 0, len(self.write), self.read_length, self.address
        ) + self.write

    def parse_response(self, message: bytes) -> I2cTransferResult:
        """Validate a response, retaining its raw status and partial progress.

        A raised transport error requires the caller to invalidate the channel.
        The caller must handle status-specific recovery and unknown completion.
        """
        if len(message) < 10:
            raise TransportError("short I2C transfer response")
        seq, command, status, written, read, target = struct.unpack_from("<HBBHHH", message)
        if seq != self.seq or command != 0x20 or target != self.address:
            raise TransportError("I2C transfer response does not match request")
        if len(message) != 10 + read or read > self.read_length:
            raise TransportError("invalid I2C response length or read count")
        if status not in _REJECTED and status not in _EXECUTION_ERRORS and status not in (0x00, 0x07):
            raise TransportError("invalid I2C transfer status")
        requested = len(self.write)
        if written > requested and not (written == 0xFFFF and requested and status in _EXECUTION_ERRORS):
            raise TransportError("invalid I2C response write count")
        if status == 0:
            if written != requested or read != self.read_length:
                raise TransportError("incomplete successful I2C response")
        elif status in _REJECTED or status == 0x07:
            if written or read:
                raise TransportError("rejected I2C request reported progress")
        elif status == 0x10:
            if read or (written != 0 and not (requested and self.read_length and written == requested)):
                raise TransportError("invalid address NACK progress")
        elif status == 0x11:
            if not requested or read or (written != 0xFFFF and written >= requested):
                raise TransportError("invalid data NACK progress")
        if requested and self.read_length and read and written != requested:
            raise TransportError("I2C read data without completed write")
        return I2cTransferResult(status, written, message[10:])
