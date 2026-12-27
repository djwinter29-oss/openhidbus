"""SPI clock command encoding and response validation."""

from dataclasses import dataclass

from openhidbus.errors import TransportError
from openhidbus.transport.protocol import StreamHeader, _control_response

_STATUSES = frozenset((0, 1, 5, 8, 9, 10, 0x13, 0x14, 0x15))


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
        status, payload = _control_response(message, self.seq, 0x41, 4, _STATUSES)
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
