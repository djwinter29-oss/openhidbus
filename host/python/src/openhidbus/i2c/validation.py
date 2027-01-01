# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
# Copyright (c) 2027 Ji Dong

"""SMBus-style byte and length argument validation."""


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
