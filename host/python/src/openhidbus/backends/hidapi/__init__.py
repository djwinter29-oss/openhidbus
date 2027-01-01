# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
"""Private leaf facade for the Python HIDAPI binding adapter."""

from openhidbus.backends.hidapi.discovery import (
    HidInterface,
    open_interface,
    search_interfaces,
)
from openhidbus.backends.hidapi.discovery import (
    _open_interface_on_device as _open_interface_on_device,
)
from openhidbus.backends.hidapi.errors import (
    HidApiBindingError,
    HidApiEnumerationError,
)
from openhidbus.backends.hidapi.filters import HidFilter
from openhidbus.backends.hidapi.transport import (
    HidApiBinding,
    HidDevice,
    HidHandle,
)
from openhidbus.backends.hidapi.transport import (
    _create_binding_device as _create_binding_device,
)
from openhidbus.backends.hidapi.transport import (
    _load_binding as _load_binding,
)

__all__ = [
    "HidApiBindingError",
    "HidApiEnumerationError",
    "HidApiBinding",
    "HidDevice",
    "HidHandle",
    "HidInterface",
    "HidFilter",
    "open_interface",
    "search_interfaces",
]
