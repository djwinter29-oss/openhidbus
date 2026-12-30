# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Host session and shared channel coordination."""

from openhidbus.session.connection import HidSession
from openhidbus.session.discovery import open_session

__all__ = ["HidSession", "open_session"]
