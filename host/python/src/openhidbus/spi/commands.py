# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Pure SPI channel request and response codecs."""

from dataclasses import dataclass

from openhidbus.codecs import StreamHeader, _control_response
from openhidbus.errors import TransportError, UnsupportedOperationError, _check_limit
from openhidbus.spi.info import SpiCapabilities, SpiInfo

_CLOCK_STATUSES = frozenset((0, 1, 5, 8, 9, 10, 0x13, 0x14, 0x15))
_RESET_STATUSES = frozenset((0, 1, 4, 5, 6, 8, 9, 10, 0x13, 0x14, 0x15))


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
        status, payload = _control_response(message, self.seq, 0x41, 4, _CLOCK_STATUSES)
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
        status, _ = _control_response(
            message, self.seq, 0x42, 0, _RESET_STATUSES
        )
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
            self.cs_polarity_mask, self.settings,
            self.post_transfer_delay_us, self.word_delay_us,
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
            + (self.post_transfer_delay_us + (max_bytes - 1) * self.word_delay_us)
            * caps.min_hz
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


_REJECTED = frozenset((0x01, 0x04, 0x05, 0x06, 0x08, 0x09, 0x0A, 0x0B))
_EXECUTION_ERRORS = frozenset((0x13, 0x14, 0x15))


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
            raise UnsupportedOperationError(
                "chip-select polarity does not match the channel"
            )
        _check_limit("SPI write", len(self.write), "max_write", self.capabilities.max_write)
        _check_limit("SPI read", self.read_length, "max_read", self.capabilities.max_read)
        if not self.write and not self.read_length:
            raise ValueError("empty SPI exchange")

        bytes_clocked = (
            len(self.write) + self.read_length
            if self.half_duplex and self.write and self.read_length
            else max(len(self.write), self.read_length)
        )
        _check_limit(
            "SPI exchange", bytes_clocked, "max_exchange", self.capabilities.max_exchange
        )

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
        if (
            header.seq != self.seq
            or header.cmd != 0x40
            or header.target != self.target
        ):
            raise TransportError("SPI exchange response does not match request")
        if (
            header.read_count > self.read_length
            or len(message) != 10 + header.read_count
        ):
            raise TransportError("invalid SPI response length or read count")

        status = header.status
        if status not in _REJECTED | _EXECUTION_ERRORS | {0x00}:
            raise TransportError("invalid SPI exchange status")

        written = header.write_count
        received = header.read_count
        requested = len(self.write)
        if status == 0:
            if written != requested or received != self.read_length:
                raise TransportError("incomplete successful SPI response")
        elif status in _REJECTED:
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
