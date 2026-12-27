"""I²C clock command encoding and response validation."""

from dataclasses import dataclass

from openhidbus.errors import TransportError
from openhidbus.transport.protocol import StreamHeader, _control_response

_STATUSES = frozenset((0, 1, 4, 5, 8, 9, 10, 0x13, 0x14, 0x15))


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
        status, payload = _control_response(message, self.seq, 0x21, 4, _STATUSES)
        if status:
            return status, None
        committed = int.from_bytes(payload, "little")
        if committed != self.rate_hz:
            raise TransportError("I2C clock response does not match requested rate")
        return status, committed
