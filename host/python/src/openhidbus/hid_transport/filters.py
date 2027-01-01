# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
"""Generic HID transport interface search criteria."""

from dataclasses import dataclass


@dataclass(frozen=True)
class HidFilter:
    """Exact metadata filters; None leaves a field unrestricted."""

    selector: str | None = None
    vendor_id: int | None = None
    product_id: int | None = None
    usage_page: int | None = None
    usage: int | None = None

    def __post_init__(self) -> None:
        if self.selector is not None and (not isinstance(self.selector, str) or not self.selector):
            raise ValueError("HID selector filter must be a nonempty string")
        for name in ("vendor_id", "product_id", "usage_page", "usage"):
            value = getattr(self, name)
            minimum = 1 if name in ("vendor_id", "product_id") else 0
            if value is not None and (
                not isinstance(value, int)
                or isinstance(value, bool)
                or not minimum <= value <= 0xFFFF
            ):
                raise ValueError(f"invalid HID {name} filter")
