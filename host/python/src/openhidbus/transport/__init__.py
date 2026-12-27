"""HID transport and shared protocol implementation."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .adapter import HidAdapter, open_adapter

__all__ = ["HidAdapter", "open_adapter"]


def __getattr__(name: str) -> object:
    if name not in __all__:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from .adapter import HidAdapter, open_adapter

    return {"HidAdapter": HidAdapter, "open_adapter": open_adapter}[name]
