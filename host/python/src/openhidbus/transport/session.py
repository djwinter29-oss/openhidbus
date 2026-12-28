"""Compatibility imports for the host session."""

from openhidbus.session.connection import HidSession, discover_selectors, open_session

__all__ = ["HidSession", "discover_selectors", "open_session"]
