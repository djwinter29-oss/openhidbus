# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Process-isolated native HID backend behavior."""

import subprocess
from time import monotonic

import pytest

from openhidbus.backends.hidapi_process import (
    HidProcessBusyError,
    HidProcessError,
    ProcessHidDevice,
)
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


def test_busy_process_owner_reports_diagnostic_as_not_attempted():
    device = ProcessHidDevice("tests.backends.process_device")
    worker = NativeCallWorker("test-process-hid-diagnostic")
    try:
        device.open_path(b"fake")
        with pytest.raises(TimeoutError, match="exceeded"):
            worker.invoke(lambda: device.read(64, 100), 0.05)

        started = monotonic()
        with pytest.raises(
            HidProcessBusyError, match="diagnostic INFO was not attempted"
        ):
            device.get_feature_report_if_idle(0x20, 64)
        assert monotonic() - started < 0.05
    finally:
        assert worker.wait_idle(1)
        worker.close()
        device.close()


def test_unexpected_child_error_retains_operation_and_remote_type():
    device = ProcessHidDevice("tests.backends.process_device")
    try:
        device.open_path(b"fake")
        with pytest.raises(HidProcessError) as caught:
            device.get_feature_report(0xFF, 64)
        assert caught.value.operation == "get_feature_report"
        assert caught.value.remote_type == "RuntimeError"
    finally:
        device.close()


def test_process_close_reports_pending_owner_for_retry(monkeypatch):
    device = ProcessHidDevice("tests.backends.process_device")
    device.open_path(b"fake")
    original = device._process.wait
    monkeypatch.setattr(
        device._process,
        "wait",
        lambda timeout: (_ for _ in ()).throw(
            subprocess.TimeoutExpired("hid-owner", timeout)
        ),
    )

    with pytest.raises(OSError, match="cleanup is still pending"):
        device.close()

    monkeypatch.setattr(device._process, "wait", original)
    device.close()
