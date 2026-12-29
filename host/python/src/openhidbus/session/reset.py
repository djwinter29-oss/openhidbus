# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Caller assertions and outcomes for explicitly authorized recovery."""

from dataclasses import dataclass
from typing import NoReturn

from openhidbus.codecs import DeviceIdentity
from openhidbus.errors import UnsupportedOperationError


@dataclass(frozen=True)
class ChannelResetAuthorization:
    """Evidence required before a channel reset can be submitted."""

    synchronized_history: bool
    board_reset_safe: bool
    clock_was_set: bool


@dataclass(frozen=True)
class SystemResetAuthorization:
    """Evidence required before an adapter-wide System Reset."""

    no_prior_reset_can_arrive: bool
    board_wide_reset_safe: bool


@dataclass(frozen=True)
class SystemResetOutcome:
    """One reset write outcome; acceptance is not restart confirmation."""

    accepted: bool | None
    prior_session_id: int
    selector: str | None = None
    prior_identity: DeviceIdentity | None = None
    error: BaseException | None = None


@dataclass(frozen=True)
class ChannelResetResult:
    """A successful channel-reset result with its required INFO snapshot."""

    status: int
    channel_info: object


def require_reset_safety() -> NoReturn:
    """Refuse reset until safety for every affected channel is established."""
    raise UnsupportedOperationError(
        "USB reset is unavailable until adapter-wide SPI safety can be assessed"
    )
