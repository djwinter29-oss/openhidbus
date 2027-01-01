# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Generic HID transport and OHBP adapter selection."""

import sys
from types import ModuleType, SimpleNamespace

import pytest

from openhidbus.adapter.runtime import discovery
from openhidbus.adapter.runtime.discovery import open_backend
from openhidbus.errors import NotFoundError, TransportError, UnsupportedOperationError
from openhidbus.hid_transport import (
    HidFilter,
    HidHandle,
    HidInterface,
    open_interface,
    search_interfaces,
    transport,
)
from tests.adapter.runtime.fakes import install_fake_hid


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
    monkeypatch.setattr(transport, "sys", SimpleNamespace(platform=platform))
    assert discovery._load_hid() is sys.modules[expected]


def test_load_hid_does_not_use_libusb_hid_module_on_linux(monkeypatch):
    module = ModuleType("hid")
    module.device = lambda: None
    module.enumerate = lambda vendor_id=0, product_id=0: []
    monkeypatch.setitem(sys.modules, "hid", module)
    monkeypatch.setitem(sys.modules, "hidraw", None)
    monkeypatch.setattr(discovery, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(transport, "sys", SimpleNamespace(platform="linux"))
    with pytest.raises(UnsupportedOperationError, match="check openhidbus installation"):
        discovery._load_hid()


def test_load_hid_rejects_a_module_with_the_wrong_api(monkeypatch):
    module = ModuleType("hid")
    monkeypatch.setitem(sys.modules, "hid", module)
    monkeypatch.setattr(discovery, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(transport, "sys", SimpleNamespace(platform="win32"))
    with pytest.raises(UnsupportedOperationError, match="not a hidapi binding"):
        discovery._load_hid()


def test_load_hid_reports_missing_binding(monkeypatch):
    for name in ("hid", "hidraw"):
        monkeypatch.delitem(sys.modules, name, raising=False)

    def missing_module(name):
        raise ModuleNotFoundError(name)

    monkeypatch.setattr(transport, "import_module", missing_module)
    monkeypatch.setattr(transport, "sys", SimpleNamespace(platform="linux"))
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
    from openhidbus.adapter.runtime.discovery import enumerate_candidates, select_candidate
    from openhidbus.hid_transport import HidInterface

    class Module:
        def enumerate(self, vendor_id=0, product_id=0):
            return [
                {"path": "", "usage_page": 0xFF4F, "usage": 0x4842},
                {"path": None, "usage_page": 0xFF4F, "usage": 0x4842},
                {"path": "/dev/hidraw9", "usage_page": 0x0001, "usage": 0x0006},
                {"path": "/dev/hidraw3", "usage_page": 0xFF4F, "usage": 0x4842},
            ]

    assert [item.path for item in enumerate_candidates(Module())] == [b"/dev/hidraw3"]
    with pytest.raises(NotFoundError, match="not found"):
        select_candidate([HidInterface(b"/dev/hidraw3")], "/dev/hidraw4")


def test_candidate_selection_inspects_optional_usb_metadata():
    from openhidbus.adapter.runtime.discovery import enumerate_candidates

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

    (interface,) = enumerate_candidates(Module())
    assert (interface.path, interface.bus_type, interface.interface_number) == (
        b"usb-ohbp",
        1,
        2,
    )


def test_candidate_selection_rejects_invalid_usb_metadata():
    from openhidbus.adapter.runtime.discovery import enumerate_candidates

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
    from openhidbus.adapter.runtime.discovery import enumerate_candidates
    from openhidbus.adapter.runtime.reports import read_report_descriptor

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


def test_generic_hidapi_filter_returns_typed_interfaces():
    class Module:
        def enumerate(self, vendor_id=0, product_id=0):
            return [
                {
                    "path": b"ohbp",
                    "vendor_id": 0x1209,
                    "product_id": 0x0001,
                    "usage_page": 0xFF4F,
                    "usage": 0x4842,
                    "bus_type": 1,
                    "interface_number": 2,
                },
                {
                    "path": b"other-usage",
                    "vendor_id": 0x1209,
                    "product_id": 0x0001,
                    "usage_page": 1,
                    "usage": 6,
                },
                {
                    "path": b"other-product",
                    "vendor_id": 0x1209,
                    "product_id": 0x0002,
                    "usage_page": 0xFF4F,
                    "usage": 0x4842,
                },
            ]

    interfaces = search_interfaces(
        HidFilter(vendor_id=0x1209, product_id=0x0001, usage_page=0xFF4F, usage=0x4842),
        binding=Module(),
    )
    assert interfaces == [
        HidInterface(
            path=b"ohbp",
            vendor_id=0x1209,
            product_id=0x0001,
            usage_page=0xFF4F,
            usage=0x4842,
            bus_type=1,
            interface_number=2,
        )
    ]


def test_hidapi_search_and_open_hide_binding_setup(monkeypatch):
    module = install_fake_hid(monkeypatch, (b"hid-a", b"hid-b"))
    interfaces = search_interfaces(HidFilter(selector="hid-b"))
    assert [interface.path for interface in interfaces] == [b"hid-b"]
    assert not module.opened
    device = open_interface(interfaces[0])
    try:
        assert isinstance(device, HidHandle)
        assert module.handle.path == b"hid-b"
        assert device.write(b"\x01\x02") == 2
    finally:
        device.close()
    assert module.handle.closed
    assert search_interfaces(HidFilter(selector="missing")) == []


def test_hidapi_handle_delegates_io_and_normalizes_read_results(monkeypatch):
    module = install_fake_hid(monkeypatch)
    calls = []

    def read(size, timeout_ms=0):
        calls.append((size, timeout_ms))
        return [1, 2] if timeout_ms else []

    monkeypatch.setattr(module.handle, "read", read, raising=False)
    device = open_interface(HidInterface(b"hid-path-0"))
    try:
        assert device.read(64, timeout_ms=100) == b"\x01\x02"
        assert device.read(64) == b""
        assert calls == [(64, 100), (64, 0)]
        assert device.get_feature_report(1, 64) == bytes(module.handle.features[1])
        assert device.get_report_descriptor() == bytes(module.handle.get_report_descriptor())
        assert device.write(b"\x02\x03") == 2
        assert device.send_feature_report(b"\x03\x04") == 2
        assert module.handle.output == [b"\x02\x03"]
        assert module.handle.feature_output == [b"\x03\x04"]
    finally:
        device.close()
    assert module.handle.closed


@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("read", (64,)),
        ("write", (b"\x01\x02",)),
        ("get_feature_report", (1, 64)),
        ("send_feature_report", (b"\x01\x02",)),
        ("get_report_descriptor", ()),
        ("close", ()),
    ],
)
def test_hidapi_handle_preserves_native_failures_without_retry(monkeypatch, method, args):
    module = install_fake_hid(monkeypatch)
    calls = []
    failure = OSError("native failure")

    def fail(*arguments):
        calls.append(arguments)
        raise failure

    device = open_interface(HidInterface(b"hid-path-0"))
    monkeypatch.setattr(module.handle, method, fail, raising=False)
    try:
        with pytest.raises(OSError) as caught:
            getattr(device, method)(*args)
        assert caught.value is failure
        assert len(calls) == 1
    finally:
        if method != "close":
            device.close()


def test_hidapi_handle_preserves_short_write_counts(monkeypatch):
    module = install_fake_hid(monkeypatch)
    monkeypatch.setattr(module.handle, "write", lambda report: 1)
    monkeypatch.setattr(module.handle, "send_feature_report", lambda report: -1)
    device = open_interface(HidInterface(b"hid-path-0"))
    try:
        assert device.write(b"\x01\x02") == 1
        assert device.send_feature_report(b"\x01\x02") == -1
    finally:
        device.close()


def test_hidapi_search_does_not_assume_ohbp_usage(monkeypatch):
    module = install_fake_hid(monkeypatch)
    module.enumerate = lambda vendor_id=0, product_id=0: [
        {"path": b"keyboard", "usage_page": 1, "usage": 6},
        {"path": b"mouse", "usage_page": 1, "usage": 2},
    ]
    interfaces = search_interfaces(HidFilter(usage_page=1, usage=6))
    assert [interface.path for interface in interfaces] == [b"keyboard"]
    assert not module.opened


@pytest.mark.parametrize(
    "values",
    [
        {"vendor_id": True},
        {"product_id": 0},
        {"product_id": 0x10000},
        {"usage_page": -1},
        {"usage": False},
        {"selector": ""},
    ],
)
def test_hidapi_filters_reject_invalid_values(values):
    with pytest.raises(ValueError):
        HidFilter(**values)


@pytest.mark.parametrize("cleanup_fails", [False, True])
@pytest.mark.parametrize("failure_type", [OSError, KeyboardInterrupt])
def test_hidapi_failed_open_closes_handle_and_preserves_failures(
    monkeypatch, cleanup_fails, failure_type
):
    module = install_fake_hid(monkeypatch)
    failure = failure_type("open failed")
    cleanup = OSError("close failed")

    def fail_open(path):
        raise failure

    def close():
        module.handle.closed = True
        if cleanup_fails:
            raise cleanup

    monkeypatch.setattr(module.handle, "open_path", fail_open)
    monkeypatch.setattr(module.handle, "close", close)
    with pytest.raises(failure_type, match="open failed") as caught:
        open_interface(HidInterface(b"hid-path-0"))
    assert caught.value is failure
    assert module.handle.closed
    if cleanup_fails:
        assert caught.value.__cause__ is cleanup


@pytest.mark.parametrize("interface", [None, HidInterface(b""), "not-an-interface"])
def test_hidapi_invalid_open_does_not_create_handle(monkeypatch, interface):
    module = install_fake_hid(monkeypatch)
    with pytest.raises(ValueError):
        open_interface(interface)
    assert not module.opened
