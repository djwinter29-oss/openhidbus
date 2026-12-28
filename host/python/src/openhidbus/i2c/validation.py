# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Input validation shared by I²C operations and codecs."""

from openhidbus.errors import UnsupportedOperationError


def _address(value: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0x08 <= value <= 0x77:
        raise ValueError("I2C address must be in the range 0x08 to 0x77")
    return value


def _byte(value: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 255:
        raise ValueError("value must be a byte")
    return value


def _length(value: int, maximum: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= maximum:
        raise ValueError(f"length must be between 1 and {maximum}")
    return value


def _force(value: bool | None) -> None:
    if value is not None and value is not False:
        raise UnsupportedOperationError("force is not supported")
