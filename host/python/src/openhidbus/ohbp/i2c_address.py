# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
# Copyright (c) 2027 Ji Dong

"""Explicit I²C address modes and validation shared by OHBP operations."""

from dataclasses import dataclass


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
