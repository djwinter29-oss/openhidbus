# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
"""Private package facade for the HIDAPI backend."""

from __future__ import annotations

from typing import TYPE_CHECKING

from openhidbus.backends.api import DEFAULT_TOTAL_WAIT_ALLOWANCE_MS

if TYPE_CHECKING:
    from .backend import HidApiBackend as HidApiBackend


def discover_selectors() -> tuple[str, ...]:
    """List candidate adapter selectors without opening interfaces."""
    from .discovery import discover_selectors as _discover

    return _discover()


def discover_selectors_until(deadline: float) -> tuple[str, ...]:
    """Enumerate selectors within a caller-managed bounded discovery operation."""
    from .discovery import discover_selectors_until as _discover

    return _discover(deadline)


def open_backend(
    selector: str | None = None,
    *,
    bus_io: bool = False,
    total_wait_allowance_ms: int = DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
) -> HidApiBackend:
    """Open an adapter through the default bounded discovery path."""
    from .discovery import open_backend as _open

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
) -> HidApiBackend:
    """Open an adapter within an existing caller-managed discovery deadline."""
    from .discovery import open_backend_until as _open

    return _open(
        selector,
        bus_io=bus_io,
        total_wait_allowance_ms=total_wait_allowance_ms,
        deadline=deadline,
        retain_discovery_deadline=retain_discovery_deadline,
    )


def new_discovery_deadline() -> float:
    """Create the standard absolute deadline for backend discovery."""
    from .backend import _new_discovery_deadline

    return _new_discovery_deadline()


def check_discovery_deadline(deadline: float | None) -> None:
    """Raise DiscoveryDeadlineExpired if an absolute discovery deadline elapsed."""
    from .backend import _check_discovery_deadline

    _check_discovery_deadline(deadline)


__all__ = [
    "check_discovery_deadline",
    "discover_selectors",
    "discover_selectors_until",
    "new_discovery_deadline",
    "open_backend",
    "open_backend_until",
]
