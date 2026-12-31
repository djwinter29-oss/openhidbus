# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Interface between SPI operations and the transport layer."""

from concurrent.futures import Future
from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from openhidbus.session.reset import (
    ChannelResetAuthorization,
    ChannelResetResult,
)
from openhidbus.spi.info import SpiCapabilities, SpiInfo


@dataclass(frozen=True)
class SpiSettings:
    """Complete channel settings for an SPI exchange."""

    cs_polarity_mask: int
    automatic_select_disabled: bool = False
    three_wire: bool = False
    post_transfer_delay_us: int = 0
    word_delay_us: int = 0

    def __post_init__(self) -> None:
        for value, maximum in (
            (self.cs_polarity_mask, 0xFF),
            (self.post_transfer_delay_us, 0xFFFF),
            (self.word_delay_us, 0xFE),
        ):
            if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= maximum:
                raise ValueError("invalid SPI setting")
        if not isinstance(self.automatic_select_disabled, bool) or not isinstance(
            self.three_wire, bool
        ):
            raise ValueError("SPI setting flags must be booleans")


@dataclass(frozen=True)
class SpiExchangeResult:
    """Successful exchange result and accepted committed clock in Hz."""

    data: bytes
    clock_hz: int


@dataclass(frozen=True)
class SpiClockResult:
    """Successful peer clock result and its verified INFO snapshot."""

    status: int
    accepted_rate_hz: int
    info: SpiInfo


@dataclass(frozen=True)
class SpiConfigResult:
    """Successful peer configuration result and its verified INFO snapshot."""

    status: int
    accepted_settings: SpiSettings
    info: SpiInfo


@dataclass(frozen=True)
class SpiSelectSelection:
    """One external-selection handoff associated with one exchange."""

    chip_select: int
    active_high: bool


@dataclass(frozen=True)
class SpiSelectOutcome:
    """Observed logical outcome passed to the external-select owner."""

    selection: SpiSelectSelection
    peer_result: object | None
    error: BaseException | None
    not_submitted: bool
    completion_unknown: bool
    attribution: str


class SpiExternalSelectCoordinator(Protocol):
    """Board-specific external-select preparation and cleanup owner."""

    def prepare_exchange(self, selection: SpiSelectSelection) -> None: ...

    def finish_exchange(self, outcome: SpiSelectOutcome) -> None: ...

    def notify(self, event: "SpiSelectEvent") -> None: ...


class SpiSelectEvent(Enum):
    """Lifecycle events that can affect external select safety."""

    EXCHANGE_ABORT = "exchange_abort"
    CHANNEL_RESET = "channel_reset"
    SYSTEM_RESET = "system_reset"
    SESSION_CHANGE = "session_change"
    SESSION_CLOSE = "session_close"


class SpiChannel(Protocol):
    """A prepared SPI channel handle.

    Implementations can use :class:`SpiExchange` to encode requests and validate
    correlated responses before mapping peer failures to public errors.
    An exchange must serialize clock configuration and the entire bus operation
    with all users through this adapter session. The handle does not reserve
    shared hardware from external users. Before bus activity the implementation
    must prepare any required clock change, validate its response and INFO, and
    confirm session and readiness. Empty write means a read-only exchange; zero
    read length means write-only. When both counts are nonzero, half-duplex
    reads after the write; full-duplex reads while writing. The fill byte is used
    for read clocks without write data. It must not split or retry an exchange.
    Before each exchange, verify the complete configuration and polarity mask
    against trusted board wiring. If these conditions cannot be established,
    refuse the exchange before bus activity. With no settings supplied,
    preserve the current channel configuration. A ``None`` speed captures
    the current clock under the channel gate.

    Raise DeviceError only for a valid peer response and UnsupportedOperationError
    only if no bus exchange was submitted. Honor peer-reported inhibited
    states before allowing subsequent operations.
    """

    @property
    def capabilities(self) -> SpiCapabilities: ...

    @property
    def board_polarity_mask(self) -> int:
        """Return the trusted channel-wide mask, fixed for the handle's lifetime."""
        ...

    @property
    def external_select_cleanup(self) -> Future[None] | None:
        """Return the retained external-select cleanup, if one was started."""
        ...

    def read_info(self) -> SpiInfo: ...

    def set_clock(self, ceiling_hz: int) -> SpiClockResult: ...

    def set_config(self, settings: SpiSettings) -> SpiConfigResult: ...

    def reset(self, authorization: ChannelResetAuthorization) -> ChannelResetResult: ...

    def exchange(
        self,
        chip_select: int,
        mode: int,
        lsb_first: bool,
        cs_high: bool,
        speed_hz: int | None,
        write: bytes,
        read_length: int,
        *,
        half_duplex: bool = False,
        fill: int = 0,
        settings: SpiSettings | None = None,
    ) -> SpiExchangeResult: ...

    def invalidate(self) -> None:
        """Invalidate outstanding work on the channel."""
        ...

    def close(self) -> None: ...
