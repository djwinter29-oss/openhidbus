# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
# Copyright (c) 2027 Ji Dong

"""Adapter status and caller-directed reset authorization and recovery."""

from concurrent.futures import Future
from dataclasses import dataclass

from openhidbus.errors import TransportError
from openhidbus.ohbp.reports import DeviceIdentity, SystemStatus


@dataclass(frozen=True)
class AdapterStatus:
    """Opened identity and a fresh System Reset status, without channel INFO."""

    identity: DeviceIdentity
    system_status: SystemStatus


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


class SystemResetRecoveryTimeout(TransportError):
    """Restart was not confirmed in time; observe late cleanup through completion."""

    def __init__(self, completion: Future[None]) -> None:
        super().__init__("System Reset restart was not confirmed in time")
        self.completion = completion
