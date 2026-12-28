# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Adapter-wide reset authorization."""

from typing import NoReturn

from openhidbus.errors import UnsupportedOperationError


def require_reset_safety() -> NoReturn:
    """Refuse reset until safety for every affected channel is established."""
    raise UnsupportedOperationError(
        "USB reset is unavailable until adapter-wide SPI safety can be assessed"
    )
