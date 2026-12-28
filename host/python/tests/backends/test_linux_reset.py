# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Linux direct USB reset path validation without hardware access."""

import sys
from pathlib import Path

import pytest

from openhidbus.adapter import open_adapter
from openhidbus.errors import OpenHidBusError, UnsupportedOperationError

if sys.platform == "linux":
    from openhidbus.backends import linux_reset as linux

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux USB reset tests")


def test_usb_device_node_maps_selected_interface_to_bus_address(monkeypatch, tmp_path):
    device = tmp_path / "physical" / "1-2"
    interface = device / "1-2:1.0"
    interface.mkdir(parents=True)
    (device / "busnum").write_text("1\n")
    (device / "devnum").write_text("7\n")
    (tmp_path / "1-2:1.0").symlink_to(interface)
    monkeypatch.setattr(linux, "_LINUX_USB_SYSFS", tmp_path)

    assert linux._usb_device_node(b"1-2:1.0") == Path("/dev/bus/usb/001/007")


@pytest.mark.parametrize("path", [b"/dev/hidraw0", b"../1-2:1.0", b"1-2:1.0/extra"])
def test_usb_device_node_rejects_untrusted_paths(path):
    with pytest.raises(OpenHidBusError, match="Linux direct access"):
        linux._usb_device_node(path)


def test_usb_reset_uses_linux_usbdevfs_ioctl_and_closes_descriptor(monkeypatch):
    calls = []
    monkeypatch.setattr(linux, "_usb_device_node", lambda _: Path("/dev/fake-usb"))
    monkeypatch.setattr(linux.os, "open", lambda *args: 73)
    monkeypatch.setattr(linux.fcntl, "ioctl", lambda *args: calls.append(args))
    monkeypatch.setattr(linux.os, "close", lambda fd: calls.append(("close", fd)))

    linux._reset_usb_device(b"1-2:1.0")

    assert calls == [(73, linux._USBDEVFS_RESET, 0), ("close", 73)]


def test_usb_reset_preserves_ioctl_failure_when_close_fails(monkeypatch):
    failure = OSError("reset ioctl failed")
    cleanup = OSError("descriptor close failed")

    def fail_ioctl(*args):
        raise failure

    def fail_close(fd):
        raise cleanup

    monkeypatch.setattr(linux, "_usb_device_node", lambda _: Path("/dev/fake-usb"))
    monkeypatch.setattr(linux.os, "open", lambda *args: 73)
    monkeypatch.setattr(linux.fcntl, "ioctl", fail_ioctl)
    monkeypatch.setattr(linux.os, "close", fail_close)

    with pytest.raises(OpenHidBusError, match="USB adapter reset failed") as caught:
        linux._reset_usb_device(b"1-2:1.0")

    assert caught.value.__cause__ is failure
    close_error, = caught.value.cleanup_errors
    assert close_error is cleanup


def test_direct_open_refuses_reset_without_board_safety(monkeypatch):
    def unexpected_reset(path):
        pytest.fail("reset must not be issued without adapter-wide safety")

    monkeypatch.setattr(linux, "_reset_usb_device", unexpected_reset)
    with pytest.raises(UnsupportedOperationError, match="SPI safety"):
        open_adapter(reset_usb_on_start=True)
