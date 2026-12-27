"""Compatibility imports for the former protocol.framing module."""

from .hid import ResponseReassembler, fragment_message, normalize_report

__all__ = ["ResponseReassembler", "fragment_message", "normalize_report"]
