# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Internal execution contracts and shared HID runtime for adapter APIs.

Host modules import execution contracts and operations from this package only.
Concrete HIDAPI and channel-runtime modules are implementation details.
"""

from openhidbus.adapter.runtime.api import (
    DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
    Backend,
    BackendChannel,
    ChannelResetAuthorization,
    ChannelResetResult,
    DiscoveryDeadlineExpired,
    HidDiscoveryTimeout,
    InvalidFeatureReportError,
    OpenedBackend,
    Request,
    SystemResetAuthorization,
    SystemResetOutcome,
    SystemResetRecoveryTimeout,
    control_execution_failed,
    control_rejected_before_execution,
)
from openhidbus.adapter.runtime.lifetime import ChannelLifetime
from openhidbus.adapter.runtime.native import DeadlineOperation
from openhidbus.adapter.runtime.requests import _StreamRequest as _StreamRequest


def discover_selectors() -> tuple[str, ...]:
    """List candidate adapter selectors without opening interfaces."""
    from openhidbus.adapter.runtime.discovery import discover_selectors as _discover

    return _discover()


def discover_selectors_until(deadline: float) -> tuple[str, ...]:
    """Enumerate selectors within a caller-managed bounded discovery operation."""
    from openhidbus.adapter.runtime.discovery import discover_selectors_until as _discover

    return _discover(deadline)


def open_backend(
    selector: str | None = None,
    *,
    bus_io: bool = False,
    total_wait_allowance_ms: int = DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
) -> Backend:
    """Open an adapter through the default bounded discovery path."""
    from openhidbus.adapter.runtime.discovery import open_backend as _open

    return _open(
        selector,
        bus_io=bus_io,
        total_wait_allowance_ms=total_wait_allowance_ms,
    )


def open_backend_until(
    selector: str | None,
    *,
    bus_io: bool,
    total_wait_allowance_ms: int,
    deadline: float,
    retain_discovery_deadline: bool,
) -> Backend:
    """Open an adapter within an existing caller-managed discovery deadline."""
    from openhidbus.adapter.runtime.discovery import open_backend_until as _open

    return _open(
        selector,
        bus_io=bus_io,
        total_wait_allowance_ms=total_wait_allowance_ms,
        deadline=deadline,
        retain_discovery_deadline=retain_discovery_deadline,
    )


def new_discovery_deadline() -> float:
    """Create the standard absolute deadline for backend discovery."""
    from openhidbus.adapter.runtime.backend import _new_discovery_deadline as _new_deadline

    return _new_deadline()


def check_discovery_deadline(deadline: float | None) -> None:
    """Raise DiscoveryDeadlineExpired if an absolute discovery deadline elapsed."""
    from openhidbus.adapter.runtime.backend import _check_discovery_deadline as _check_deadline

    _check_deadline(deadline)


__all__ = [
    "Backend",
    "BackendChannel",
    "ChannelLifetime",
    "ChannelResetAuthorization",
    "ChannelResetResult",
    "DEFAULT_TOTAL_WAIT_ALLOWANCE_MS",
    "DeadlineOperation",
    "DiscoveryDeadlineExpired",
    "HidDiscoveryTimeout",
    "InvalidFeatureReportError",
    "OpenedBackend",
    "Request",
    "SystemResetAuthorization",
    "SystemResetOutcome",
    "SystemResetRecoveryTimeout",
    "check_discovery_deadline",
    "control_execution_failed",
    "control_rejected_before_execution",
    "discover_selectors",
    "discover_selectors_until",
    "new_discovery_deadline",
    "open_backend",
    "open_backend_until",
]
