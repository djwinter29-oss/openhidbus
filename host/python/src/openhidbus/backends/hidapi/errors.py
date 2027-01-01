# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
"""Errors raised inside the HIDAPI adapter package."""


class HidApiBindingError(RuntimeError):
    """Raised when no supported Python HIDAPI binding is available."""

    def __init__(self, message: str, *, incomplete: bool = False) -> None:
        super().__init__(message)
        self.incomplete = incomplete


class HidApiEnumerationError(RuntimeError):
    """Raised when a binding returns malformed interface metadata."""
