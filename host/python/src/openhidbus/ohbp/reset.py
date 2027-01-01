# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Caller evidence and outcomes for an explicit adapter-wide reset."""

from dataclasses import dataclass

from openhidbus.ohbp.reports import DeviceIdentity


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
