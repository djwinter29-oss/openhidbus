"""Compatibility imports for the host session."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from openhidbus.session.connection import HidSession, open_session

__all__ = ["HidSession", "open_session"]


def __getattr__(name: str) -> object:
    if name not in __all__:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from openhidbus.session.connection import HidSession, open_session

    return {"HidSession": HidSession, "open_session": open_session}[name]
