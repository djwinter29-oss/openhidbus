# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
"""Acquire an adapter and operate it through one decoded OHBP handle."""

from openhidbus.ohbp.handle import AdapterHandle

__all__ = ["get_adapter", "AdapterHandle"]


def get_adapter(selector: str | None = None) -> AdapterHandle | None:
    """Open the first matching adapter, or return None when none matches.

    Enumeration order is not stable. Use an exact selector when identity matters.
    Opening, validation and timeout failures raise; a failed candidate is not skipped.
    """
    from openhidbus.ohbp._adapter import get_adapter as acquire

    return acquire(selector)
