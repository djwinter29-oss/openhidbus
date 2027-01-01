# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Exercise the installed native HIDAPI binding without opening any adapter."""

import os
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

import pytest

import openhidbus
from openhidbus.adapter.runtime import discover_selectors
from openhidbus.adapter.runtime.discovery import _load_hid

_BINDING_NAME = "hidraw" if sys.platform == "linux" else "hid"
if find_spec(_BINDING_NAME) is None:
    pytest.skip("the hidapi binding is not installed", allow_module_level=True)


def test_native_binding_is_imported_in_the_host():
    binding = _load_hid()
    assert binding.__name__ == _BINDING_NAME
    assert sys.modules[_BINDING_NAME] is binding


def test_native_binding_rejects_an_absent_path():
    binding = _load_hid()
    device = binding.device()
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
