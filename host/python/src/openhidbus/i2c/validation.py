# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Input validation shared by I²C operations and codecs."""

from dataclasses import dataclass

from openhidbus.errors import UnsupportedOperationError


@dataclass(frozen=True)
class I2cAddress:
    """An I²C address whose mode is explicit, regardless of its value."""

    value: int
    is_ten_bit: bool

    def __post_init__(self) -> None:
        if not isinstance(self.is_ten_bit, bool):
            raise ValueError("I2C address mode must be a boolean")
        if not self.is_ten_bit:
            _address(self.value)
        elif (
            not isinstance(self.value, int)
            or isinstance(self.value, bool)
            or not 0 <= self.value <= 0x3FF
        ):
            raise ValueError("ten-bit I2C address must be in the range 0x000 to 0x3ff")

    @classmethod
    def seven_bit(cls, value: int) -> "I2cAddress":
        return cls(value, is_ten_bit=False)

    @classmethod
    def ten_bit(cls, value: int) -> "I2cAddress":
        return cls(value, is_ten_bit=True)


def _address(value: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0x08 <= value <= 0x77:
        raise ValueError("I2C address must be in the range 0x08 to 0x77")
    return value


def _byte(value: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 255:
        raise ValueError("value must be a byte")
    return value


def _length(value: int, maximum: int | None = None) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError("length must be at least 1")
    if maximum is not None and value > maximum:
        raise ValueError(f"length must be between 1 and {maximum}")
    return value


def _force(value: bool | None) -> None:
    if value is not None and value is not False:
        raise UnsupportedOperationError("force is not supported")
