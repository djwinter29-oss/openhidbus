# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Composed adapter lifecycle and decoded device status."""

from openhidbus.adapter.facade import (
    AdapterStatus,
    HidAdapter,
    discover_adapters,
    open_adapter,
)
from openhidbus.adapter.reports import DeviceIdentity, SystemStatus

__all__ = [
    "AdapterStatus",
    "DeviceIdentity",
    "SystemStatus",
    "HidAdapter",
    "discover_adapters",
    "open_adapter",
]
