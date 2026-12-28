# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

import os
from types import SimpleNamespace

import pytest

from openhidbus.backends import hidapi
from openhidbus.errors import TransportError, UnsupportedOperationError


@pytest.fixture
def usb_interface(tmp_path, monkeypatch):
    if os.name == "nt":
        pytest.skip("Linux sysfs paths contain colons and require symbolic links")
    root = tmp_path / "usb"
    interface = root / "1-1" / "1-1:1.0"
    interface.mkdir(parents=True)
    for name, value in {
        "bInterfaceClass": "03",
        "bInterfaceSubClass": "00",
        "bInterfaceProtocol": "00",
        "bNumEndpoints": "02",
    }.items():
        (interface / name).write_text(value)
    (interface.parent / "speed").write_text("12")
    for name, address in (("ep_01", "01"), ("ep_81", "81")):
        endpoint = interface / name
        endpoint.mkdir()
        for field, value in {
            "bEndpointAddress": address, "bmAttributes": "03",
            "wMaxPacketSize": "0040", "bInterval": "01",
        }.items():
            (endpoint / field).write_text(value)
    bus = tmp_path / "bus"
    bus.mkdir()
    (bus / interface.name).symlink_to(interface, target_is_directory=True)
    hidraw = tmp_path / "hidraw"
    (hidraw / "hidraw0").mkdir(parents=True)
    hid_device = interface / "0003:1234:5678.0001"
    hid_device.mkdir()
    (hidraw / "hidraw0" / "device").symlink_to(hid_device, target_is_directory=True)
    monkeypatch.setattr(hidapi, "_LINUX_USB_SYSFS", bus)
    monkeypatch.setattr(hidapi, "_LINUX_HIDRAW_SYSFS", hidraw)
    monkeypatch.setattr(hidapi.sys, "platform", "linux")
    return interface


def test_usb_interface_rejects_unrecognized_platform(monkeypatch):
    monkeypatch.setattr(hidapi, "sys", SimpleNamespace(platform="other"))
    with pytest.raises(UnsupportedOperationError, match="unavailable on this platform"):
        hidapi.validate_usb_interface(b"1-1:1.0")


@pytest.mark.parametrize("path", [b"1-1:1.0", b"/dev/hidraw0"])
def test_usb_interface_validates_full_speed_endpoints(usb_interface, path):
    hidapi.validate_usb_interface(path)


def test_usb_interface_accepts_high_speed_interval(usb_interface):
    (usb_interface.parent / "speed").write_text("480")
    (usb_interface / "ep_81" / "bInterval").write_text("04")
    hidapi.validate_usb_interface(b"1-1:1.0")


@pytest.mark.parametrize(("relative", "value"), [
    ("bInterfaceClass", "ff"),
    ("bInterfaceSubClass", "01"),
    ("bInterfaceProtocol", "01"),
    ("bNumEndpoints", "03"),
    ("../speed", "5000"),
    ("ep_01/bEndpointAddress", "81"),
    ("ep_01/bmAttributes", "02"),
    ("ep_81/wMaxPacketSize", "0020"),
    ("ep_81/bInterval", "02"),
])
def test_usb_interface_rejects_nonconforming_properties(usb_interface, relative, value):
    (usb_interface / relative).write_text(value)
    with pytest.raises(TransportError):
        hidapi.validate_usb_interface(b"1-1:1.0")


def test_usb_interface_rejects_missing_properties_for_mapped_path(usb_interface):
    os.unlink(usb_interface / "ep_81" / "wMaxPacketSize")
    with pytest.raises(TransportError, match="cannot validate"):
        hidapi.validate_usb_interface(b"1-1:1.0")


def test_usb_interface_allows_unmapped_hid_path_with_warning(usb_interface, caplog):
    hidapi.validate_usb_interface(b"unmappable")
    assert "USB interface properties are unavailable" in caplog.text
