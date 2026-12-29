# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

import os
import sys
from pathlib import Path

import pytest

from openhidbus.backends import hidapi, linux_hidraw
from openhidbus.backends.hidapi import read_feature_report
from openhidbus.errors import TransportError, UnsupportedOperationError

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux hidraw backend")


def _mapped_sysfs(tmp_path, monkeypatch):
    interface = tmp_path / "usb" / "1-1" / "1-1:1.0"
    interface.mkdir(parents=True)
    bus = tmp_path / "usb-bus"
    bus.mkdir()
    (bus / interface.name).symlink_to(interface, target_is_directory=True)
    hidraw_root = tmp_path / "sys-class-hidraw"
    node = hidraw_root / "hidraw4"
    node.mkdir(parents=True)
    hid_device = interface / "0003:1234:5678.0001"
    hid_device.mkdir()
    (node / "device").symlink_to(hid_device, target_is_directory=True)
    monkeypatch.setattr(hidapi, "_LINUX_USB_SYSFS", bus)
    monkeypatch.setattr(hidapi, "_LINUX_HIDRAW_SYSFS", hidraw_root)
    return interface


def test_linux_hidraw_path_maps_only_the_selected_interface(tmp_path, monkeypatch):
    interface = _mapped_sysfs(tmp_path, monkeypatch)

    assert linux_hidraw.linux_hidraw_path(b"1-1:1.0") == Path("/dev/hidraw4")
    assert interface.name == "1-1:1.0"


def test_linux_hidraw_path_rejects_ambiguous_mappings(tmp_path, monkeypatch):
    _mapped_sysfs(tmp_path, monkeypatch)
    root = hidapi._LINUX_HIDRAW_SYSFS
    duplicate = root / "hidraw5"
    duplicate.mkdir()
    (duplicate / "device").symlink_to(
        root / "hidraw4" / "device"
    )

    with pytest.raises(TransportError, match="exactly one hidraw node"):
        linux_hidraw.linux_hidraw_path(b"1-1:1.0")


def test_linux_hidraw_path_rejects_unmapped_paths():
    with pytest.raises(UnsupportedOperationError, match="cannot map"):
        linux_hidraw.linux_hidraw_path(b"../hidraw0")


def test_feature_reader_issues_fixed_size_read_and_closes(monkeypatch):
    import fcntl

    monkeypatch.setattr(
        linux_hidraw, "linux_hidraw_path", lambda _path: Path("/dev/hidraw4")
    )
    opened = []
    closed = []
    monkeypatch.setattr(
        linux_hidraw.os,
        "open",
        lambda path, flags: opened.append((path, flags)) or 17,
    )
    monkeypatch.setattr(linux_hidraw.os, "close", closed.append)
    report = bytes((0x20,)) + bytes(63)
    calls = []

    def ioctl(fd, request, buffer, mutate):
        calls.append((fd, request, buffer[0], mutate))
        buffer[:] = report
        return len(buffer)

    monkeypatch.setattr(fcntl, "ioctl", ioctl)
    reader = linux_hidraw.LinuxHidrawFeatureReader(b"1-1:1.0")

    assert read_feature_report(reader, 0x20) == report
    assert opened == [(Path("/dev/hidraw4"), os.O_RDONLY | os.O_CLOEXEC)]
    assert calls == [(17, 0xC0404807, 0x20, True)]
    reader.close()
    reader.close()
    assert closed == [17]


def test_feature_reader_rejects_short_feature_report(monkeypatch):
    import fcntl

    monkeypatch.setattr(
        linux_hidraw, "linux_hidraw_path", lambda _path: Path("/dev/hidraw4")
    )
    monkeypatch.setattr(linux_hidraw.os, "open", lambda *_args: 17)
    monkeypatch.setattr(linux_hidraw.os, "close", lambda _fd: None)
    monkeypatch.setattr(fcntl, "ioctl", lambda *_args: 8)
    reader = linux_hidraw.LinuxHidrawFeatureReader(b"1-1:1.0")

    with pytest.raises(TransportError, match="unexpected report length"):
        read_feature_report(reader, 0x20)

    reader.close()


def test_feature_reader_reports_open_failure(monkeypatch):
    monkeypatch.setattr(
        linux_hidraw, "linux_hidraw_path", lambda _path: Path("/dev/hidraw4")
    )
    failure = OSError("permission denied")

    def fail_open(*_args):
        raise failure

    monkeypatch.setattr(linux_hidraw.os, "open", fail_open)
    with pytest.raises(TransportError, match="failed to open independent") as caught:
        linux_hidraw.LinuxHidrawFeatureReader(b"1-1:1.0")

    assert caught.value.__cause__ is failure
