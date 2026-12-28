"""Compatibility imports for the shared protocol codecs."""

from openhidbus.codecs import (
    DeviceIdentity,
    ResponseReassembler,
    StreamHeader,
    _control_response,
    _validate_reset_ready,
    fragment_message,
    normalize_report,
)

__all__ = [
    "DeviceIdentity",
    "ResponseReassembler",
    "StreamHeader",
    "_control_response",
    "_validate_reset_ready",
    "fragment_message",
    "normalize_report",
]
