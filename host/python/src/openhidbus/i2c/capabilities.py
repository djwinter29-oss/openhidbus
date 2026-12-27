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
    count_prefixed_read: bool = False
    read_direction_probe: bool = False

    def __post_init__(self) -> None:
        limits = (self.max_write, self.max_read, self.max_message_size)
        if any(
            not isinstance(value, int) or isinstance(value, bool)
            for value in limits
        ):
            raise ValueError("I2C capability limits must be integers")
        if any(
            not isinstance(value, bool)
            for value in (
                self.write_read,
                self.probe,
                self.count_prefixed_read,
                self.read_direction_probe,
            )
        ):
            raise ValueError("I2C capability flags must be booleans")
        if not 14 <= self.max_message_size <= 1022:
            raise ValueError("invalid maximum message size")
        if not 1 <= self.max_write <= self.max_message_size - 10:
            raise ValueError("invalid maximum write length")
        if not 1 <= self.max_read <= self.max_message_size - 10:
            raise ValueError("invalid maximum read length")
