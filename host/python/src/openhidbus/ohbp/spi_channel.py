# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
# Copyright (c) 2027 Ji Dong

"""OHBP SPI channel interface and caller-supplied select safety contract."""

from concurrent.futures import Future
from dataclasses import dataclass
from enum import Enum
from typing import Literal, Protocol

from openhidbus._channels import ChannelResetAuthorization, ChannelResetResult
from openhidbus.ohbp.spi_info import SpiCapabilities, SpiInfo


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
    """Selection and SPI mode needed to prepare before the first clock edge."""

    chip_select: int
    active_high: bool
    mode: int


@dataclass(frozen=True)
class SpiSelectOutcome:
    """Response attribution and transport completion evidence for the select owner.

    Verified attribution means the peer response was correlated to this request;
    it does not prove that physical SPI activity has stopped. In particular,
    ``INTERNAL`` can leave the peripheral clocking after a valid response.
    """

    selection: SpiSelectSelection
    peer_result: object | None
    error: BaseException | None
    not_submitted: bool
    completion_unknown: bool
    attribution: Literal["verified", "unverified"]


class SpiExternalSelectCoordinator(Protocol):
    """Board-specific external-select preparation and cleanup owner.

    Callbacks must not re-enter the SPI session. Preparation must establish that
    other external selects are inactive and this selection is ready at its
    requested polarity before clocks start. A successful finish must establish
    that this select is inactive and disarmed, with no pending work able to
    reassert it. For unverified or uncertain outcomes, use board-specific
    recovery; do not assume immediate deassertion is safe. Raise if safety
    cannot be established. The asynchronous finish callback may overlap session
    lifecycle notifications, including an individual channel-handle close, so
    the coordinator must synchronize its hardware access and preserve
    uncertainty across those events.
    """

    def prepare_exchange(self, selection: SpiSelectSelection) -> None:
        """Prepare selection before clocks; ``selection.mode`` is the requested mode."""
        ...

    def finish_exchange(self, outcome: SpiSelectOutcome) -> None:
        """Finish safely; return only when inactive/disarmed state is confirmed."""
        ...

    def notify(self, event: "SpiSelectEvent") -> None:
        """Preserve select safety evidence across a lifecycle event."""
        ...


class SpiSelectEvent(Enum):
    """Lifecycle events that can affect external select safety."""

    EXCHANGE_ABORT = "exchange_abort"
    CHANNEL_CLOSE = "channel_close"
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
