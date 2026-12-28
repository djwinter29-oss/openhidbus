"""Compatibility imports for the host-side adapter facade."""

from openhidbus.adapter.facade import (
    AdapterStatus,
    HidAdapter,
    discover_adapters,
    open_adapter,
)

__all__ = ["AdapterStatus", "HidAdapter", "discover_adapters", "open_adapter"]
