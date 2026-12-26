"""I²C channel capability limits."""

from dataclasses import dataclass


@dataclass(frozen=True)
class I2cCapabilities:
    """Validated transfer limits and supported optional operations."""

    max_write: int
    max_read: int
    max_message_size: int
    write_read: bool = False
    probe: bool = False

    def __post_init__(self) -> None:
        if not 14 <= self.max_message_size <= 1022:
            raise ValueError("invalid maximum message size")
        if not 1 <= self.max_write <= self.max_message_size - 10:
            raise ValueError("invalid maximum write length")
        if not 1 <= self.max_read <= self.max_message_size - 10:
            raise ValueError("invalid maximum read length")
