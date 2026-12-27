"""Interface between SPI operations and the transport layer."""

from dataclasses import dataclass
from typing import Protocol

from .capabilities import SpiCapabilities


@dataclass(frozen=True)
class SpiExchangeResult:
    """Successful exchange result and the verified committed clock in Hz."""

    data: bytes
    clock_hz: int


class SpiChannel(Protocol):
    """An exclusively owned, prepared SPI channel.

    Implementations can use :class:`SpiExchange` to encode requests and validate
    correlated responses before mapping peer failures to public errors.
    An exchange must serialize clock configuration and the entire bus operation
    with all users of the channel and shared hardware. Before bus activity the
    implementation must set the requested ceiling, validate the clock response and
    confirm INFO, session and readiness. Empty write means a read-only exchange
    with fill byte zero; zero read length means write-only. With both directions,
    it must use full duplex. It must not split or retry an exchange.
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
