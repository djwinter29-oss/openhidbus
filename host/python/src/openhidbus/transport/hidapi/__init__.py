"""Read-only HIDAPI adapter access."""

from .adapter import HidAdapter, open_adapter

__all__ = ["HidAdapter", "open_adapter"]
