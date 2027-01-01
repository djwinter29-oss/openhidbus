# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Composed adapter lifecycle and decoded device status."""

from openhidbus.adapter.facade import (
    AdapterStatus,
    HidAdapter,
    discover_adapters,
    open_adapter,
)

__all__ = [
    "AdapterStatus",
    "HidAdapter",
    "discover_adapters",
    "open_adapter",
]
