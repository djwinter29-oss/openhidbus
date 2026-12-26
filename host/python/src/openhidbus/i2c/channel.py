"""Interface between I²C operations and a host channel provider."""

from typing import Protocol

from .capabilities import I2cCapabilities


class I2cChannel(Protocol):
    """An exclusively owned, prepared channel supplied by a host backend.

    Providers must serialize shared-channel operations, validate and correlate
    responses, invalidate unsafe sessions and never retry uncertain operations.
    """

    @property
    def capabilities(self) -> I2cCapabilities: ...

    def transfer(self, address: int, write: bytes, read_length: int) -> bytes: ...

    def invalidate(self) -> None:
        """Stop all users of the channel after a transport failure."""
        ...

    def close(self) -> None: ...
