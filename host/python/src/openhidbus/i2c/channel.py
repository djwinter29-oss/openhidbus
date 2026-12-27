"""Interface between I²C operations and the transport layer."""

from typing import Protocol

from openhidbus.i2c.capabilities import I2cCapabilities
from openhidbus.i2c.transfer import I2cTransferResult


class I2cChannel(Protocol):
    """A prepared channel handle supplied by a host adapter.

    Implementations must serialize shared-channel operations, validate and
    correlate responses, invalidate unsafe sessions and never retry uncertain
    operations. Raise DeviceError only for a valid peer response and
    UnsupportedOperationError only if no bus transfer was submitted. Honor
    peer-reported inhibited states before allowing subsequent operations.
    This handle does not reserve the physical bus from external users.
    """

    @property
    def capabilities(self) -> I2cCapabilities: ...

    def transfer(self, address: int, write: bytes, read_length: int) -> bytes: ...

    def transfer_counted(
        self, address: int, write: bytes, max_read_count: int
    ) -> I2cTransferResult: ...

    def probe_read(self, address: int) -> I2cTransferResult: ...

    def invalidate(self) -> None:
        """Stop all users of the channel after a transport failure."""
        ...

    def close(self) -> None: ...
