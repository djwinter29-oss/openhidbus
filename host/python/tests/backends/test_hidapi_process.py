# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Process-isolated native HID backend behavior."""

from time import monotonic

import pytest

from openhidbus.backends.hidapi_process import ProcessHidDevice
from openhidbus.session.native import NativeCallWorker


def test_blocked_native_call_cannot_hold_host_timeout_arbiter():
    device = ProcessHidDevice("tests.backends.process_device")
    worker = NativeCallWorker("test-process-hid")
    try:
        device.open_path(b"fake")
        started = monotonic()
        with pytest.raises(TimeoutError, match="exceeded"):
            worker.invoke(lambda: device.read(64, 100), 0.05)
        assert monotonic() - started < 0.15
    finally:
        assert worker.wait_idle(1)
        worker.close()
        device.close()
