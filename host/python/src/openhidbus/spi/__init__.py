# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""SpiDev-style compatibility wrapper."""

from openhidbus.spi.spidev import SpiDev, verify_spidev_settings

__all__ = [
    "SpiDev",
    "verify_spidev_settings",
]
