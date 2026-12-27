"""Compatibility import for the former HIDAPI transport package."""

from . import HidAdapter, open_adapter

__all__ = ["HidAdapter", "open_adapter"]
