"""Validated SPI channel capabilities."""

from dataclasses import dataclass


@dataclass(frozen=True)
class SpiCapabilities:
    """Limits and settings derived from a validated SPI INFO report."""

    max_write: int
    max_read: int
    max_exchange: int
    max_message_size: int
    min_hz: int
    max_hz: int
    modes: int
    cs_count: int
    cs_high: int = 0
    lsb_first: bool = False

    def __post_init__(self) -> None:
        numeric = (
            self.max_write, self.max_read, self.max_exchange,
            self.max_message_size, self.min_hz, self.max_hz,
            self.modes, self.cs_count, self.cs_high,
        )
        if any(not isinstance(value, int) or isinstance(value, bool) for value in numeric):
            raise ValueError("SPI capabilities must be integers")
        if not isinstance(self.lsb_first, bool):
            raise ValueError("invalid SPI bit-order capability")
        if not 15 <= self.max_message_size <= 1022:
            raise ValueError("invalid maximum message size")
        if not 1 <= self.max_exchange <= 0xFFFF:
            raise ValueError("invalid maximum exchange length")
        if not 1 <= self.max_write <= min(self.max_exchange, self.max_message_size - 11):
            raise ValueError("invalid maximum write length")
        if not 1 <= self.max_read <= min(self.max_exchange, self.max_message_size - 10):
            raise ValueError("invalid maximum read length")
        if not 1 <= self.min_hz <= self.max_hz <= 0xFFFFFFFF:
            raise ValueError("invalid SPI clock range")
        if not 1 <= self.modes <= 0x0F:
            raise ValueError("invalid SPI modes")
        if not 1 <= self.cs_count <= 8 or not 0 <= self.cs_high < (1 << self.cs_count):
            raise ValueError("invalid SPI chip-select capabilities")
