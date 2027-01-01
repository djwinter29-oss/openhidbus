# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
"""Private leaf facade for generic HID transport over the HIDAPI binding."""

from openhidbus.backends.hid_transport.discovery import (
    HidInterface,
    open_interface,
    search_interfaces,
)
from openhidbus.backends.hid_transport.discovery import (
    _open_interface_on_device as _open_interface_on_device,
)
from openhidbus.backends.hid_transport.errors import (
    HidApiBindingError,
    HidApiEnumerationError,
)
from openhidbus.backends.hid_transport.filters import HidFilter
from openhidbus.backends.hid_transport.transport import HidHandle
from openhidbus.backends.hid_transport.transport import (
    _create_binding_device as _create_binding_device,
)
from openhidbus.backends.hid_transport.transport import (
    _HidApiBinding as _HidApiBinding,
)
from openhidbus.backends.hid_transport.transport import (
    _HidDevice as _HidDevice,
)
from openhidbus.backends.hid_transport.transport import (
    _load_binding as _load_binding,
)

__all__ = [
    "HidApiBindingError",
    "HidApiEnumerationError",
    "HidHandle",
    "HidInterface",
    "HidFilter",
    "open_interface",
    "search_interfaces",
]
