"""Interface between SPI operations and the transport layer."""

from dataclasses import dataclass
from typing import Protocol

from openhidbus.spi.capabilities import SpiCapabilities


@dataclass(frozen=True)
class SpiExchangeResult:
    """Successful exchange result and the verified committed clock in Hz."""

    data: bytes
    clock_hz: int


class SpiChannel(Protocol):
    """A prepared SPI channel handle.

    Implementations can use :class:`SpiExchange` to encode requests and validate
    correlated responses before mapping peer failures to public errors.
    An exchange must serialize clock configuration and the entire bus operation
    with all users through this adapter session. The handle does not reserve
    shared hardware from external users. Before bus activity the
    implementation must set the requested ceiling, validate the clock response and
    confirm INFO, session and readiness. Empty write means a read-only exchange
    with fill byte zero; zero read length means write-only. With both directions,
    it must use full duplex. It must not split or retry an exchange.
    Before each exchange, confirm automatic select is enabled, four-wire mode
    is active, and both requested delays are zero; an unsupported word-delay
    field is reported as 0xff in INFO. Verify the complete polarity mask against
    trusted board wiring, not just the selected line. If these conditions cannot
    be established, refuse the exchange before bus activity. The
    :func:`verify_spidev_settings` helper checks one validated INFO snapshot.

    Raise DeviceError only for a valid peer response and UnsupportedOperationError
    only if no bus exchange was submitted. Honor peer-reported inhibited
    states before allowing subsequent operations.
    """

    @property
    def capabilities(self) -> SpiCapabilities: ...

    def exchange(
        self, chip_select: int, mode: int, lsb_first: bool, cs_high: bool,
        speed_hz: int, write: bytes, read_length: int,
    ) -> SpiExchangeResult: ...

    def invalidate(self) -> None:
        """Stop all users of the channel after a transport failure."""
        ...

    def close(self) -> None: ...
