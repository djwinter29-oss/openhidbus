# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Exercise the installed native HIDAPI binding without opening any adapter."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

import openhidbus
from openhidbus.backends.hidapi_process import ProcessHidDevice
from openhidbus.session.connection import _load_hid, _requires_process_hidapi, discover_selectors

pytest.importorskip("hid")


def test_native_binding_uses_process_owner():
    module = _load_hid()
    assert _requires_process_hidapi(module)


def test_process_owner_runs_native_binding_and_rejects_absent_path():
    device = ProcessHidDevice(_load_hid().__name__)
    try:
        with pytest.raises(OSError):
            device.open_path(b"openhidbus-absent-hid-path")
    finally:
        device.close()


def test_native_discovery_enumerates_without_opening():
    assert all(isinstance(selector, str) for selector in discover_selectors())


def test_cli_lists_devices_with_native_binding():
    environment = os.environ.copy()
    package_root = str(Path(openhidbus.__file__).resolve().parents[1])
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, (package_root, environment.get("PYTHONPATH")))
    )
    result = subprocess.run(
        [sys.executable, "-m", "openhidbus.cli", "device", "list"],
        capture_output=True,
        text=True,
        env=environment,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "candidates" in result.stdout
