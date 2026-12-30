# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Pure I²C channel request and response codecs."""

from dataclasses import dataclass

from openhidbus.codecs import StreamHeader, _control_response
from openhidbus.errors import TransportError, UnsupportedOperationError
from openhidbus.i2c.info import I2cCapabilities
from openhidbus.i2c.validation import I2cAddress, _address

_CLOCK_STATUSES = frozenset((0, 1, 4, 5, 8, 9, 10, 0x13, 0x14, 0x15))
_RESET_STATUSES = frozenset((0, 1, 4, 5, 6, 8, 9, 10, 0x13, 0x14, 0x15))


@dataclass(frozen=True)
class I2cClock:
    """An exact I²C clock request and its response-correlation context."""

    requires_info = True
    seq: int
    rate_hz: int

    def __post_init__(self) -> None:
        StreamHeader(self.seq, 0x21, 0, 0, 0, 0)
        if (
            not isinstance(self.rate_hz, int)
            or isinstance(self.rate_hz, bool)
            or not 1 <= self.rate_hz <= 1_000_000
        ):
            raise ValueError("invalid I2C clock rate")

    def encode(self) -> bytes:
        """Return the unframed clock request."""
        return StreamHeader(self.seq, 0x21, 0, 0, 0, 0).encode() + self.rate_hz.to_bytes(
            4, "little"
        )

    def parse_response(self, message: bytes) -> tuple[int, int | None]:
        """Return peer status and committed rate; callers must check fresh INFO."""
        status, payload = _control_response(message, self.seq, 0x21, 4, _CLOCK_STATUSES)
        if status:
            return status, None
        committed = int.from_bytes(payload, "little")
        if committed != self.rate_hz:
            raise TransportError("I2C clock response does not match requested rate")
        return status, committed


@dataclass(frozen=True)
class I2cReset:
    """A caller-authorized I²C channel reset."""

    requires_info = True
    seq: int

    def __post_init__(self) -> None:
        StreamHeader(self.seq, 0x22, 0, 0, 0, 0)

    def encode(self) -> bytes:
        return StreamHeader(self.seq, 0x22, 0, 0, 0, 0).encode()

    def parse_response(self, message: bytes) -> int:
        status, _ = _control_response(
            message, self.seq, 0x22, 0, _RESET_STATUSES
        )
        return status


_REJECTED = frozenset((0x01, 0x04, 0x05, 0x06, 0x08, 0x09, 0x0A, 0x0B))
_EXECUTION_ERRORS = frozenset((0x10, 0x11, 0x12, 0x13, 0x14, 0x15))
_COUNT_ERROR = 0x16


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
    address: int | I2cAddress
    write: bytes
    read_length: int
    capabilities: I2cCapabilities
    count_prefixed: bool = False
    read_probe: bool = False

    def __post_init__(self) -> None:  # noqa: C901 - mirrors protocol field rules
        if (
            not isinstance(self.seq, int)
            or isinstance(self.seq, bool)
            or not 1 <= self.seq <= 0xFFFF
        ):
            raise ValueError("sequence must be between 1 and 65535")
        if isinstance(self.address, I2cAddress):
            if self.address.is_ten_bit:
                if self.read_probe:
                    raise ValueError("read-direction probe requires a seven-bit address")
                if not self.capabilities.ten_bit:
                    raise UnsupportedOperationError("ten-bit I2C addressing is not supported")
        else:
            _address(self.address)
        if not isinstance(self.write, bytes):
            raise ValueError("write data must be bytes")
        if (
            not isinstance(self.read_length, int)
            or isinstance(self.read_length, bool)
            or self.read_length < 0
        ):
            raise ValueError("invalid read length")
        if not isinstance(self.count_prefixed, bool) or not isinstance(self.read_probe, bool):
            raise ValueError("transfer mode flags must be booleans")
        if self.count_prefixed and self.read_probe:
            raise ValueError("count-prefixed reads and read probes are exclusive")
        if len(self.write) > self.capabilities.max_write:
            raise ValueError("transfer exceeds channel limits")
        if self.read_probe:
            if self.write or self.read_length:
                raise ValueError("read-direction probe has no payload or data count")
            if not self.capabilities.read_direction_probe:
                raise UnsupportedOperationError("read-direction probe is not supported")
        elif self.count_prefixed:
            if self.read_length != min(256, self.capabilities.max_read):
                raise ValueError(
                    "count-prefixed response capacity must equal "
                    "min(256, max_read)"
                )
            if not self.capabilities.count_prefixed_read:
                raise UnsupportedOperationError("count-prefixed read is not supported")
            if self.write and not self.capabilities.write_read:
                raise UnsupportedOperationError("combined write-read is not supported")
        else:
            if self.read_length > self.capabilities.max_read:
                raise ValueError("transfer exceeds channel limits")
            if self.write and self.read_length and not self.capabilities.write_read:
                raise UnsupportedOperationError("combined write-read is not supported")
            if not self.write and not self.read_length and not self.capabilities.probe:
                raise UnsupportedOperationError("address probe is not supported")

    @property
    def _target(self) -> int:
        if isinstance(self.address, I2cAddress):
            return self.address.value | (0x8000 if self.address.is_ten_bit else 0)
        return self.address

    def encode(self) -> bytes:
        """Return the unframed request message."""
        write_count = 0xFFFF if self.read_probe else len(self.write)
        read_count = 0xFFFF if self.count_prefixed else self.read_length
        return StreamHeader(
            self.seq, 0x20, 0, write_count, read_count, self._target
        ).encode() + self.write

    def parse_response(self, message: bytes) -> I2cTransferResult:  # noqa: C901 - mirrors protocol field rules
        """Validate a response, retaining its raw status and partial progress.

        A raised transport error requires the caller to invalidate the channel.
        The caller must handle status-specific recovery and unknown completion.
        """
        header = StreamHeader.decode(message)
        if (
            header.seq != self.seq
            or header.cmd != 0x20
            or header.target != self._target
        ):
            raise TransportError("I2C transfer response does not match request")
        status = header.status
        written = header.write_count
        read = header.read_count
        if len(message) != 10 + read or read > self.read_length:
            raise TransportError("invalid I2C response length or read count")
        valid_statuses = _REJECTED | _EXECUTION_ERRORS | {0x00, 0x07}
        if self.count_prefixed:
            valid_statuses = valid_statuses | {_COUNT_ERROR}
        if status not in valid_statuses:
            raise TransportError("invalid I2C transfer status")
        requested = len(self.write)
        if (
            written > requested
            and not (written == 0xFFFF and requested and status in _EXECUTION_ERRORS)
        ):
            raise TransportError("invalid I2C response write count")
        if self.read_probe and (written or read):
            raise TransportError("read-direction probe reported data progress")
        if status == 0:
            if self.count_prefixed:
                if (
                    written != requested
                    or read < 2
                    or message[10] == 0
                    or read != message[10] + 1
                ):
                    raise TransportError("invalid successful count-prefixed read")
            elif written != requested or read != self.read_length:
                raise TransportError("incomplete successful I2C response")
        elif status in _REJECTED or status == 0x07:
            if written or read:
                raise TransportError("rejected I2C request reported progress")
        elif status == _COUNT_ERROR:
            count = message[10] if read == 1 else None
            if (
                not self.count_prefixed
                or written != requested
                or count is None
                or count != 0 and count + 1 <= self.capabilities.max_read
            ):
                raise TransportError("invalid count-error response")
        elif status == 0x10:
            if (
                read
                or (written != 0 and not (requested and self.read_length and written == requested))
            ):
                raise TransportError("invalid address NACK progress")
        elif status == 0x11 and (
            not requested or read or (written != 0xFFFF and written >= requested)
        ):
            raise TransportError("invalid data NACK progress")
        if self.count_prefixed and status in _EXECUTION_ERRORS and read:
            count = message[10]
            invalid_count = count == 0 or count + 1 > self.capabilities.max_read
            if invalid_count and (status != 0x15 or read != 1):
                raise TransportError("invalid partial count-prefixed response")
            if not invalid_count and read > count + 1:
                raise TransportError("invalid partial count-prefixed response")
        if requested and self.read_length and read and written != requested:
            raise TransportError("I2C read data without completed write")
        return I2cTransferResult(status, written, message[10:])
