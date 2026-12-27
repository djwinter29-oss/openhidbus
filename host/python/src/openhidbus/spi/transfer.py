"""Encode SPI exchange requests and validate their correlated v1 responses."""

from dataclasses import dataclass

from openhidbus.errors import TransportError, UnsupportedOperationError
from openhidbus.spi.capabilities import SpiCapabilities
from openhidbus.transport.protocol import StreamHeader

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
            (self.read_length, 0, self.capabilities.max_read, "read length"),
            (self.fill, 0, 0xFF, "fill byte"),
        )
        for value, minimum, maximum, name in integers:
            if (
                not isinstance(value, int)
                or isinstance(value, bool)
                or not minimum <= value <= maximum
            ):
                raise ValueError(f"invalid SPI {name}")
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
        if len(self.write) > self.capabilities.max_write:
            raise ValueError("SPI write exceeds channel limits")
        if not self.write and not self.read_length:
            raise ValueError("empty SPI exchange")

        bytes_clocked = (
            len(self.write) + self.read_length
            if self.half_duplex and self.write and self.read_length
            else max(len(self.write), self.read_length)
        )
        if bytes_clocked > self.capabilities.max_exchange:
            raise ValueError("SPI exchange exceeds channel limits")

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
