# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Selection behavior through the public adapter entry point."""

import os
import sys

import pytest

from openhidbus.errors import TransportError, UnsupportedOperationError
from openhidbus.session import open_session
from tests.backends.fakes import install_fake_hid


def test_linux_reset_rejects_other_platforms_before_resolving_device(monkeypatch):
    from openhidbus.backends import linux_reset

    def unexpected_node(_):
        pytest.fail("USB device must not be resolved on a non-Linux platform")

    monkeypatch.setattr(linux_reset, "_usb_device_node", unexpected_node)
    monkeypatch.setattr(linux_reset.sys, "platform", "win32")
    with pytest.raises(UnsupportedOperationError, match="requires Linux"):
        linux_reset._reset_usb_device(b"1-2:1.0")


def test_multiple_interfaces_require_explicit_path_selection(monkeypatch):
    module = install_fake_hid(monkeypatch, (b"hid-a", b"hid-b"))
    with pytest.raises(ValueError, match="multiple OHBP adapters"):
        open_session()
    with open_session("hid-a") as adapter:
        assert adapter.selector == "hid-a"
    with pytest.raises(ValueError, match="not found"):
        open_session("path:6869642d61")
    assert len(module.opened) == 1


def test_invalid_or_unrelated_hid_interfaces_are_not_opened(monkeypatch):
    module = install_fake_hid(monkeypatch, (b"other",))
    module.enumerate = lambda vendor_id=0, product_id=0: [
        {"path": b"other", "usage_page": 1, "usage": 2}
    ]
    with pytest.raises(ValueError, match="no OHBP HID interfaces"):
        open_session()
    assert not module.opened


@pytest.mark.skipif(os.name == "nt", reason="Linux sysfs paths contain colons")
def test_linux_zero_usage_is_checked_against_interface_descriptor(monkeypatch, tmp_path):
    from openhidbus.backends import hidapi as backend

    module = install_fake_hid(monkeypatch, (b"1-1:1.0",))
    module.enumerate = lambda vendor_id=0, product_id=0: [
        {"path": b"1-1:1.0", "usage_page": 0, "usage": 0}
    ]
    interface = tmp_path / "1-1:1.0" / "0003:2E8A:0000.0001"
    interface.mkdir(parents=True)
    descriptor = interface / "report_descriptor"
    descriptor.write_bytes(bytes.fromhex("06 4f ff 0a 42 48 a1 01 c0"))
    monkeypatch.setattr(backend, "_LINUX_USB_SYSFS", tmp_path)
    monkeypatch.setattr(backend.sys, "platform", "linux")

    with open_session() as adapter:
        assert adapter.selector == "1-1:1.0"

    descriptor.write_bytes(bytes.fromhex("06 4f ff 0a 42 48 a1 00 c0"))
    with pytest.raises(ValueError, match="no OHBP HID interfaces"):
        open_session()


@pytest.mark.parametrize(
    "descriptor",
    [
        "06 4f ff 0a 42 48 a1 01",
        "06 4f ff 0a 42 48 a1 01 c0 a1 01 c0",
        "06 4f ff 0a 42",
        "06 4f ff 0a 42 48 a1 01 c0 c0",
    ],
)
@pytest.mark.skipif(os.name == "nt", reason="Linux sysfs paths contain colons")
def test_linux_zero_usage_rejects_malformed_or_ambiguous_descriptor(
    monkeypatch, tmp_path, descriptor
):
    from openhidbus.backends import hidapi as backend

    module = install_fake_hid(monkeypatch, (b"1-1:1.0",))
    module.enumerate = lambda vendor_id=0, product_id=0: [
        {"path": b"1-1:1.0", "usage_page": 0, "usage": 0}
    ]
    interface = tmp_path / "1-1:1.0" / "hid"
    interface.mkdir(parents=True)
    (interface / "report_descriptor").write_bytes(bytes.fromhex(descriptor))
    monkeypatch.setattr(backend, "_LINUX_USB_SYSFS", tmp_path)
    monkeypatch.setattr(backend.sys, "platform", "linux")
    with pytest.raises(ValueError, match="no OHBP HID interfaces"):
        open_session()
    assert not module.opened


@pytest.mark.parametrize("path", [b"../1-1:1.0", b"/dev/hidraw0", b"1-1:1.0/extra"])
def test_linux_zero_usage_rejects_non_interface_paths(monkeypatch, path):
    module = install_fake_hid(monkeypatch, (path,))
    module.enumerate = lambda vendor_id=0, product_id=0: [
        {"path": path, "usage_page": 0, "usage": 0}
    ]
    with pytest.raises(ValueError, match="no OHBP HID interfaces"):
        open_session()
    assert not module.opened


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
        open_session()
    assert caught.value.__cause__ is failure
    if stage == "open":
        assert module.handle.closed


def test_failed_open_preserves_close_failure(monkeypatch):
    module = install_fake_hid(monkeypatch)
    failure = OSError("open failed")
    cleanup = OSError("close failed")

    def fail_open(path):
        raise failure

    def fail_close():
        raise cleanup

    monkeypatch.setattr(module.handle, "open_path", fail_open)
    monkeypatch.setattr(module.handle, "close", fail_close)
    message = r"open.*hidraw" if sys.platform == "linux" else "failed to open HID interface"
    with pytest.raises(TransportError, match=message) as caught:
        open_session()
    assert caught.value.__cause__ is failure
    close_error, = caught.value.cleanup_errors
    assert isinstance(close_error, TransportError)
    assert close_error.__cause__ is cleanup
