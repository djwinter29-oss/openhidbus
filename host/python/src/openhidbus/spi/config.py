"""SPI configuration command encoding and response validation."""

from dataclasses import dataclass

from openhidbus.errors import TransportError, UnsupportedOperationError
from openhidbus.spi.info import SpiInfo
from openhidbus.transport.protocol import StreamHeader, _control_response

_STATUSES = frozenset((0, 1, 4, 5, 6, 8, 9, 10, 0x13, 0x14, 0x15))


def verify_spidev_settings(info: SpiInfo, expected_polarity_mask: int) -> None:
    """Check a validated INFO snapshot against board wiring and SpiDev settings.

    The caller must supply the trusted board-wide polarity mask and ensure
    the snapshot still represents the committed configuration.
    """
    if not isinstance(info, SpiInfo):
        raise ValueError("validated SPI INFO is required")
    if (
        not isinstance(expected_polarity_mask, int)
        or isinstance(expected_polarity_mask, bool)
        or not 0 <= expected_polarity_mask < 1 << info.capabilities.cs_count
    ):
        raise ValueError("invalid expected SPI polarity mask")
    if info.capabilities.cs_high != expected_polarity_mask:
        raise UnsupportedOperationError("SPI polarity does not match board wiring")
    if info.settings or info.post_transfer_delay_us or info.word_delay_us not in (0, 0xFF):
        raise UnsupportedOperationError(
            "SPI configuration does not match SpiDev's four-wire, automatic-select, zero-delay settings"
        )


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
        status, payload = _control_response(message, self.seq, 0x43, 5, _STATUSES)
        if not status and payload != self._payload():
            raise TransportError("SPI configuration response does not echo request")
        return status
