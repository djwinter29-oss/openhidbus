# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Input validation shared by SPI operations."""

from collections.abc import Sequence

from openhidbus.errors import _check_limit


def _speed(value: int, minimum_hz: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValueError("SPI speed ceiling must be positive")
    speed = min(value, 0xFFFFFFFF)
    if speed < minimum_hz:
        raise ValueError("SPI speed ceiling is below channel minimum")
    return speed


def _data(values: Sequence[int], maximum: int) -> bytes:
    if not values:
        raise ValueError("SPI data must not be empty")
    _check_limit("SPI write", len(values), "max_write", maximum)
    if any(
        not isinstance(value, int)
        or isinstance(value, bool)
        or not 0 <= value <= 255
        for value in values
    ):
        raise ValueError("SPI values must be bytes")
    return bytes(values)
