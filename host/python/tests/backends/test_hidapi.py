# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Selection behavior through the public adapter entry point."""

import sys
from types import ModuleType, SimpleNamespace

import pytest

from openhidbus.backends.hidapi import discovery
from openhidbus.backends.hidapi.discovery import open_backend
from openhidbus.errors import NotFoundError, TransportError, UnsupportedOperationError
from tests.backends.fakes import install_fake_hid


def test_multiple_interfaces_require_explicit_path_selection(monkeypatch):
    module = install_fake_hid(monkeypatch, (b"hid-a", b"hid-b"))
    with pytest.raises(ValueError, match="multiple OHBP adapters"):
        open_backend()
    with open_backend("hid-a") as adapter:
        assert adapter.selector == "hid-a"
    with pytest.raises(NotFoundError, match="not found"):
        open_backend("path:6869642d61")
    assert len(module.opened) == 1


def test_invalid_or_unrelated_hid_interfaces_are_not_opened(monkeypatch):
    module = install_fake_hid(monkeypatch, (b"other",))
    module.enumerate = lambda vendor_id=0, product_id=0: [
        {"path": b"other", "usage_page": 1, "usage": 2}
    ]
    with pytest.raises(NotFoundError, match="no OHBP HID interfaces"):
        open_backend()
    assert not module.opened


@pytest.mark.parametrize("path", [b"1-1:1.0", b"/dev/hidraw0"])
def test_zero_usage_interfaces_are_not_candidates(monkeypatch, path):
    module = install_fake_hid(monkeypatch, (path,))
    module.enumerate = lambda vendor_id=0, product_id=0: [
        {"path": path, "usage_page": 0, "usage": 0}
    ]
    with pytest.raises(NotFoundError, match="no OHBP HID interfaces"):
        open_backend()
    assert not module.opened


@pytest.mark.parametrize(("platform", "expected"), [("linux", "hidraw"), ("win32", "hid")])
def test_load_hid_imports_platform_binding_in_host(monkeypatch, platform, expected):
    for name in ("hid", "hidraw"):
        module = ModuleType(name)
        module.device = lambda: None
        module.enumerate = lambda vendor_id=0, product_id=0: []
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(discovery, "sys", SimpleNamespace(platform=platform))
    assert discovery._load_hid() is sys.modules[expected]


def test_load_hid_does_not_use_libusb_hid_module_on_linux(monkeypatch):
    module = ModuleType("hid")
    module.device = lambda: None
    module.enumerate = lambda vendor_id=0, product_id=0: []
    monkeypatch.setitem(sys.modules, "hid", module)
    monkeypatch.setitem(sys.modules, "hidraw", None)
    monkeypatch.setattr(discovery, "sys", SimpleNamespace(platform="linux"))
    with pytest.raises(UnsupportedOperationError, match="check openhidbus installation"):
        discovery._load_hid()


def test_load_hid_rejects_a_module_with_the_wrong_api(monkeypatch):
    module = ModuleType("hid")
    monkeypatch.setitem(sys.modules, "hid", module)
    monkeypatch.setattr(discovery, "sys", SimpleNamespace(platform="win32"))
    with pytest.raises(UnsupportedOperationError, match="not a hidapi binding"):
        discovery._load_hid()


def test_load_hid_reports_missing_binding(monkeypatch):
    for name in ("hid", "hidraw"):
        monkeypatch.delitem(sys.modules, name, raising=False)

    def missing_module(name):
        raise ModuleNotFoundError(name)

    monkeypatch.setattr(discovery, "import_module", missing_module)
    with pytest.raises(UnsupportedOperationError, match="check openhidbus installation"):
        discovery._load_hid()


@pytest.mark.parametrize("stage", ["enumerate", "device", "open"])
def test_hid_os_failures_are_reported_as_transport_errors(monkeypatch, stage):
    module = install_fake_hid(monkeypatch)
    failure = OSError("HID access failed")

    def fail(*args):
        raise failure

    if stage == "open":
        module.handle.open_path = fail
    else:
        setattr(module, stage, fail)
    with pytest.raises(TransportError) as caught:
        open_backend()
    assert caught.value.__cause__ is failure
    if stage == "open":
        assert module.handle.closed


@pytest.mark.parametrize(
    ("platform", "message"),
    [
        ("linux", r"open.*hidraw"),
        ("win32", r"failed to open HID interface: open failed$"),
        ("darwin", r"failed to open HID interface: open failed$"),
    ],
)
def test_failed_open_preserves_close_failure(monkeypatch, platform, message):
    module = install_fake_hid(monkeypatch)
    monkeypatch.setattr(discovery, "sys", SimpleNamespace(platform=platform))
    failure = OSError("open failed")
    cleanup = OSError("close failed")

    def fail_open(path):
        raise failure

    def fail_close():
        raise cleanup

    monkeypatch.setattr(module.handle, "open_path", fail_open)
    monkeypatch.setattr(module.handle, "close", fail_close)
    with pytest.raises(TransportError, match=message) as caught:
        open_backend()
    assert caught.value.__cause__ is failure
    (close_error,) = caught.value.cleanup_errors
    assert isinstance(close_error, TransportError)
    assert close_error.__cause__ is cleanup


def test_candidate_selection_rejects_unusable_paths_and_entries():
    from openhidbus.backends.hidapi.transport import (
        Candidate,
        enumerate_candidates,
        select_candidate,
    )

    class Module:
        def enumerate(self, vendor_id=0, product_id=0):
            return [
                {"path": "", "usage_page": 0xFF4F, "usage": 0x4842},
                {"path": None, "usage_page": 0xFF4F, "usage": 0x4842},
                {"path": "/dev/hidraw9", "usage_page": 0x0001, "usage": 0x0006},
                {"path": "/dev/hidraw3", "usage_page": 0xFF4F, "usage": 0x4842},
            ]

    assert enumerate_candidates(Module()) == [Candidate(b"/dev/hidraw3")]
    with pytest.raises(NotFoundError, match="not found"):
        select_candidate([Candidate(b"/dev/hidraw3")], "/dev/hidraw4")


def test_candidate_selection_inspects_optional_usb_metadata():
    from openhidbus.backends.hidapi.transport import Candidate, enumerate_candidates

    class Module:
        def enumerate(self, vendor_id=0, product_id=0):
            return [
                {
                    "path": b"usb-ohbp",
                    "usage_page": 0xFF4F,
                    "usage": 0x4842,
                    "bus_type": 1,
                    "interface_number": 2,
                },
                {
                    "path": b"bluetooth-ohbp",
                    "usage_page": 0xFF4F,
                    "usage": 0x4842,
                    "bus_type": 2,
                },
            ]

    assert enumerate_candidates(Module()) == [Candidate(b"usb-ohbp", 1, 2)]


def test_candidate_selection_rejects_invalid_usb_metadata():
    from openhidbus.backends.hidapi.transport import enumerate_candidates

    class Module:
        def enumerate(self, vendor_id=0, product_id=0):
            return [
                {
                    "path": b"usb-ohbp",
                    "usage_page": 0xFF4F,
                    "usage": 0x4842,
                    "interface_number": True,
                }
            ]

    with pytest.raises(TransportError, match="interface_number"):
        enumerate_candidates(Module())


def test_backend_failures_map_to_transport_errors():
    from openhidbus.backends.hidapi.transport import enumerate_candidates, read_report_descriptor

    class Failing:
        def enumerate(self, vendor_id=0, product_id=0):
            raise OSError("enumeration failed")

        def get_report_descriptor(self):
            raise OSError("descriptor failed")

    with pytest.raises(TransportError, match="enumerate"):
        enumerate_candidates(Failing())
    with pytest.raises(TransportError, match="failed to read the HID report descriptor"):
        read_report_descriptor(Failing())
    with pytest.raises(TransportError, match="cannot read the report descriptor"):
        read_report_descriptor(object())
