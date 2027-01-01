# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
# Copyright (c) 2027 Ji Dong

"""Private channel-stream message and I2C/SPI command codecs."""

import struct
from dataclasses import dataclass

from openhidbus.errors import TransportError, UnsupportedOperationError, _check_limit
from openhidbus.ohbp.i2c_address import I2cAddress, _address
from openhidbus.ohbp.i2c_info import I2cCapabilities
from openhidbus.ohbp.spi_info import SpiCapabilities, SpiInfo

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
    message: bytes,
    seq: int,
    command: int,
    success_length: int,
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


def control_execution_failed(status: object) -> bool:
    return isinstance(status, int) and not isinstance(status, bool) and status in (0x13, 0x14)


def control_rejected_before_execution(status: object) -> bool:
    return (
        isinstance(status, int)
        and not isinstance(status, bool)
        and status in (0x01, 0x04, 0x05, 0x06, 0x09, 0x0A)
    )


_I2C_CLOCK_STATUSES = frozenset((0, 1, 4, 5, 8, 9, 10, 0x13, 0x14, 0x15))
_I2C_RESET_STATUSES = frozenset((0, 1, 4, 5, 6, 8, 9, 10, 0x13, 0x14, 0x15))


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
        status, payload = _control_response(message, self.seq, 0x21, 4, _I2C_CLOCK_STATUSES)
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
        status, _ = _control_response(message, self.seq, 0x22, 0, _I2C_RESET_STATUSES)
        return status


_I2C_REJECTED = frozenset((0x01, 0x04, 0x05, 0x06, 0x08, 0x09, 0x0A, 0x0B))
_I2C_EXECUTION_ERRORS = frozenset((0x10, 0x11, 0x12, 0x13, 0x14, 0x15))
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
        _check_limit("I2C write", len(self.write), "max_write", self.capabilities.max_write)
        if self.read_probe:
            if self.write or self.read_length:
                raise ValueError("read-direction probe has no payload or data count")
            if not self.capabilities.read_direction_probe:
                raise UnsupportedOperationError("read-direction probe is not supported")
        elif self.count_prefixed:
            if self.read_length != min(256, self.capabilities.max_read):
                raise ValueError("count-prefixed response capacity must equal min(256, max_read)")
            if not self.capabilities.count_prefixed_read:
                raise UnsupportedOperationError("count-prefixed read is not supported")
            if self.write and not self.capabilities.write_read:
                raise UnsupportedOperationError("combined write-read is not supported")
        else:
            _check_limit("I2C read", self.read_length, "max_read", self.capabilities.max_read)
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
        return (
            StreamHeader(self.seq, 0x20, 0, write_count, read_count, self._target).encode()
            + self.write
        )

    def parse_response(self, message: bytes) -> I2cTransferResult:  # noqa: C901 - mirrors protocol field rules
        """Validate a response, retaining its raw status and partial progress.

        A raised transport error requires the caller to invalidate the channel.
        The caller must handle status-specific recovery and unknown completion.
        """
        header = StreamHeader.decode(message)
        if header.seq != self.seq or header.cmd != 0x20 or header.target != self._target:
            raise TransportError("I2C transfer response does not match request")
        status = header.status
        written = header.write_count
        read = header.read_count
        if len(message) != 10 + read or read > self.read_length:
            raise TransportError("invalid I2C response length or read count")
        valid_statuses = _I2C_REJECTED | _I2C_EXECUTION_ERRORS | {0x00, 0x07}
        if self.count_prefixed:
            valid_statuses = valid_statuses | {_COUNT_ERROR}
        if status not in valid_statuses:
            raise TransportError("invalid I2C transfer status")
        requested = len(self.write)
        if written > requested and not (
            written == 0xFFFF and requested and status in _I2C_EXECUTION_ERRORS
        ):
            raise TransportError("invalid I2C response write count")
        if self.read_probe and (written or read):
            raise TransportError("read-direction probe reported data progress")
        if status == 0:
            if self.count_prefixed:
                if written != requested or read < 2 or message[10] == 0 or read != message[10] + 1:
                    raise TransportError("invalid successful count-prefixed read")
            elif written != requested or read != self.read_length:
                raise TransportError("incomplete successful I2C response")
        elif status in _I2C_REJECTED or status == 0x07:
            if written or read:
                raise TransportError("rejected I2C request reported progress")
        elif status == _COUNT_ERROR:
            count = message[10] if read == 1 else None
            if (
                not self.count_prefixed
                or written != requested
                or count is None
                or count != 0
                and count + 1 <= self.capabilities.max_read
            ):
                raise TransportError("invalid count-error response")
        elif status == 0x10:
            if read or (
                written != 0 and not (requested and self.read_length and written == requested)
            ):
                raise TransportError("invalid address NACK progress")
        elif status == 0x11 and (
            not requested or read or (written != 0xFFFF and written >= requested)
        ):
            raise TransportError("invalid data NACK progress")
        if self.count_prefixed and status in _I2C_EXECUTION_ERRORS and read:
            count = message[10]
            invalid_count = count == 0 or count + 1 > self.capabilities.max_read
            if invalid_count and (status != 0x15 or read != 1):
                raise TransportError("invalid partial count-prefixed response")
            if not invalid_count and read > count + 1:
                raise TransportError("invalid partial count-prefixed response")
        if requested and self.read_length and read and written != requested:
            raise TransportError("I2C read data without completed write")
        return I2cTransferResult(status, written, message[10:])


_SPI_CLOCK_STATUSES = frozenset((0, 1, 5, 8, 9, 10, 0x13, 0x14, 0x15))
_SPI_RESET_STATUSES = frozenset((0, 1, 4, 5, 6, 8, 9, 10, 0x13, 0x14, 0x15))


@dataclass(frozen=True)
class SpiClock:
    """A clock ceiling and the limits from validated pre-command INFO."""

    requires_info = True
    seq: int
    ceiling_hz: int
    min_hz: int
    max_hz: int
    current_hz: int

    def __post_init__(self) -> None:
        StreamHeader(self.seq, 0x41, 0, 0, 0, 0)
        values = (self.ceiling_hz, self.min_hz, self.max_hz, self.current_hz)
        if any(not isinstance(value, int) or isinstance(value, bool) for value in values):
            raise ValueError("SPI clock values must be integers")
        if not (
            1 <= self.min_hz <= self.current_hz <= self.max_hz <= 0xFFFFFFFF
            and self.min_hz <= self.ceiling_hz <= 0xFFFFFFFF
        ):
            raise ValueError("invalid SPI clock ceiling or INFO limits")

    def encode(self) -> bytes:
        """Return the unframed clock request."""
        return StreamHeader(self.seq, 0x41, 0, 0, 0, 0).encode() + self.ceiling_hz.to_bytes(
            4, "little"
        )

    def parse_response(self, message: bytes) -> tuple[int, int | None]:
        """Return peer status and committed rate; callers must check fresh INFO."""
        status, payload = _control_response(message, self.seq, 0x41, 4, _SPI_CLOCK_STATUSES)
        if status:
            return status, None
        committed = int.from_bytes(payload, "little")
        if (
            not self.min_hz <= committed <= min(self.ceiling_hz, self.max_hz)
            or (self.ceiling_hz >= self.max_hz and committed != self.max_hz)
            or (self.current_hz <= self.ceiling_hz and committed < self.current_hz)
        ):
            raise TransportError("invalid SPI clock response")
        return status, committed


@dataclass(frozen=True)
class SpiReset:
    """A caller-authorized SPI channel reset."""

    requires_info = True
    seq: int

    def __post_init__(self) -> None:
        StreamHeader(self.seq, 0x42, 0, 0, 0, 0)

    def encode(self) -> bytes:
        return StreamHeader(self.seq, 0x42, 0, 0, 0, 0).encode()

    def parse_response(self, message: bytes) -> int:
        status, _ = _control_response(message, self.seq, 0x42, 0, _SPI_RESET_STATUSES)
        return status


_CONFIG_STATUSES = frozenset((0, 1, 4, 5, 6, 8, 9, 10, 0x13, 0x14, 0x15))


@dataclass(frozen=True)
class SpiConfiguration:
    """Complete SPI configuration against a validated pre-command INFO."""

    requires_info = True
    seq: int
    info: SpiInfo
    cs_polarity_mask: int
    settings: int
    post_transfer_delay_us: int
    word_delay_us: int

    def __post_init__(self) -> None:
        StreamHeader(self.seq, 0x43, 0, 0, 0, 0)
        if not isinstance(self.info, SpiInfo):
            raise ValueError("validated SPI INFO is required")
        values = (
            self.cs_polarity_mask,
            self.settings,
            self.post_transfer_delay_us,
            self.word_delay_us,
        )
        if any(not isinstance(value, int) or isinstance(value, bool) for value in values):
            raise ValueError("SPI configuration fields must be integers")
        caps = self.info.capabilities
        if (
            not 0 <= self.cs_polarity_mask < 1 << caps.cs_count
            or not 0 <= self.settings <= 3
            or not 0 <= self.post_transfer_delay_us <= 0xFFFF
            or not 0 <= self.word_delay_us <= 0xFE
        ):
            raise ValueError("invalid SPI configuration field")
        features = self.info.config_features
        if (
            (not features & 0x01 and self.cs_polarity_mask != caps.cs_high)
            or (not features & 0x02 and self.settings & 0x01)
            or (not features & 0x04 and self.settings & 0x02)
            or (not features & 0x08 and self.post_transfer_delay_us)
            or (not features & 0x10 and self.word_delay_us)
        ):
            raise UnsupportedOperationError("SPI configuration setting is not supported")
        max_bytes = min(caps.max_exchange, caps.max_write + caps.max_read)
        required_time = (
            8_000_000 * max_bytes
            + (self.post_transfer_delay_us + (max_bytes - 1) * self.word_delay_us) * caps.min_hz
        )
        if self.info.operation_ms * 1000 * caps.min_hz < required_time:
            raise ValueError("SPI configuration exceeds channel timing limit")

    def _payload(self) -> bytes:
        return (
            bytes((self.cs_polarity_mask, self.settings))
            + self.post_transfer_delay_us.to_bytes(2, "little")
            + bytes((self.word_delay_us,))
        )

    def encode(self) -> bytes:
        """Return the unframed SET_CONFIG request."""
        return StreamHeader(self.seq, 0x43, 0, 0, 0, 0).encode() + self._payload()

    def parse_response(self, message: bytes) -> int:
        """Return peer status; after success callers must check fresh INFO."""
        status, payload = _control_response(message, self.seq, 0x43, 5, _CONFIG_STATUSES)
        if not status and payload != self._payload():
            raise TransportError("SPI configuration response does not echo request")
        return status


_SPI_REJECTED = frozenset((0x01, 0x04, 0x05, 0x06, 0x08, 0x09, 0x0A, 0x0B))
_SPI_EXECUTION_ERRORS = frozenset((0x13, 0x14, 0x15))


@dataclass(frozen=True)
class SpiTransferResult:
    """Peer status, confirmed write count and reliable received bytes."""

    status: int
    write_count: int
    read_data: bytes


@dataclass(frozen=True)
class SpiExchange:
    """A validated SPI exchange and its response-correlation context."""

    seq: int
    chip_select: int
    mode: int
    lsb_first: bool
    cs_high: bool
    half_duplex: bool
    write: bytes
    read_length: int
    capabilities: SpiCapabilities
    fill: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.capabilities, SpiCapabilities):
            raise ValueError("SPI capabilities are required")
        integers = (
            (self.seq, 1, 0xFFFF, "sequence"),
            (self.chip_select, 0, self.capabilities.cs_count - 1, "chip select"),
            (self.mode, 0, 3, "mode"),
            (self.fill, 0, 0xFF, "fill byte"),
        )
        for value, minimum, maximum, name in integers:
            if (
                not isinstance(value, int)
                or isinstance(value, bool)
                or not minimum <= value <= maximum
            ):
                raise ValueError(f"invalid SPI {name}")
        if (
            not isinstance(self.read_length, int)
            or isinstance(self.read_length, bool)
            or self.read_length < 0
        ):
            raise ValueError("invalid SPI read length")
        if not isinstance(self.write, bytes):
            raise ValueError("SPI write data must be bytes")
        if any(
            not isinstance(value, bool)
            for value in (self.lsb_first, self.cs_high, self.half_duplex)
        ):
            raise ValueError("SPI exchange flags must be booleans")
        if not self.capabilities.modes & (1 << self.mode):
            raise UnsupportedOperationError("SPI mode is not supported")
        if self.lsb_first and not self.capabilities.lsb_first:
            raise UnsupportedOperationError("LSB-first is not supported")
        if self.cs_high != bool(self.capabilities.cs_high & (1 << self.chip_select)):
            raise UnsupportedOperationError("chip-select polarity does not match the channel")
        _check_limit("SPI write", len(self.write), "max_write", self.capabilities.max_write)
        _check_limit("SPI read", self.read_length, "max_read", self.capabilities.max_read)
        if not self.write and not self.read_length:
            raise ValueError("empty SPI exchange")

        bytes_clocked = (
            len(self.write) + self.read_length
            if self.half_duplex and self.write and self.read_length
            else max(len(self.write), self.read_length)
        )
        _check_limit("SPI exchange", bytes_clocked, "max_exchange", self.capabilities.max_exchange)

    @property
    def target(self) -> int:
        """Return the encoded chip-select and exchange settings."""
        return (
            self.chip_select
            | (self.mode << 8)
            | (int(self.lsb_first) << 10)
            | (int(self.cs_high) << 11)
            | (int(self.half_duplex) << 12)
        )

    def encode(self) -> bytes:
        """Return the unframed SPI_EXCHANGE request."""
        header = StreamHeader(
            self.seq,
            0x40,
            0,
            len(self.write),
            self.read_length,
            self.target,
        )
        return header.encode() + bytes((self.fill,)) + self.write

    def parse_response(self, message: bytes) -> SpiTransferResult:
        """Validate a response, retaining peer status and reliable progress."""
        header = StreamHeader.decode(message)
        if header.seq != self.seq or header.cmd != 0x40 or header.target != self.target:
            raise TransportError("SPI exchange response does not match request")
        if header.read_count > self.read_length or len(message) != 10 + header.read_count:
            raise TransportError("invalid SPI response length or read count")

        status = header.status
        if status not in _SPI_REJECTED | _SPI_EXECUTION_ERRORS | {0x00}:
            raise TransportError("invalid SPI exchange status")

        written = header.write_count
        received = header.read_count
        requested = len(self.write)
        if status == 0:
            if written != requested or received != self.read_length:
                raise TransportError("incomplete successful SPI response")
        elif status in _SPI_REJECTED:
            if written or received:
                raise TransportError("rejected SPI exchange reported progress")
        else:
            if (
                (not requested and written)
                or (written != 0xFFFF and written > requested)
                or (not self.read_length and received)
            ):
                raise TransportError("invalid SPI response progress")
            if self.half_duplex and requested and received and written != requested:
                raise TransportError("half-duplex read preceded completed write")
            if (
                not self.half_duplex
                and requested
                and self.read_length
                and written != 0xFFFF
                and written < min(requested, received)
            ):
                raise TransportError("full-duplex progress counts are inconsistent")

        return SpiTransferResult(status, written, message[10:])
