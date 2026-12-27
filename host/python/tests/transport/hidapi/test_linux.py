"""Linux direct USB reset path validation without hardware access."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from openhidbus.errors import OpenHidBusError
from openhidbus.transport.hidapi import adapter, linux
from openhidbus.transport.hidapi.backend import Candidate
from tests.transport.hidapi.fakes import install_fake_hid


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


def test_direct_open_locks_resets_once_and_requires_changed_session_id(monkeypatch):
    module = install_fake_hid(monkeypatch)
    module.enumerate = lambda vendor_id=0, product_id=0: [
        {"path": b"1-1:1.0", "usage_page": 0xFF4F, "usage": 0x4842}
    ]
    reset_paths = []
    lock_descriptors = []
    monkeypatch.setattr(
        linux, "_reset_usb_device", lambda path: reset_paths.append(path)
    )
    monkeypatch.setattr(
        linux, "_acquire_adapter_lock", lambda path: lock_descriptors.append(path) or 73
    )
    sessions = [
        SimpleNamespace(identity=SimpleNamespace(session_id=42), closed=False),
        SimpleNamespace(identity=SimpleNamespace(session_id=43), lock_fd=None),
    ]

    class OpenedAdapter:
        def __init__(self, value):
            self.value = value
            self.identity = value.identity

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            self.value.closed = True

        def _take_ownership_lock(self, descriptor):
            self.value.lock_fd = descriptor

    opened = []

    def fake_open_candidate(hid_module, candidate, *, bus_io=False, expected_spi_cs_high=0):
        opened.append((candidate.path, bus_io, expected_spi_cs_high))
        value = sessions[1] if bus_io else sessions[0]
        return OpenedAdapter(value)

    monkeypatch.setattr(adapter, "_open_candidate", fake_open_candidate)
    active = linux.open_direct_adapter(module, Candidate(b"1-1:1.0"), 0)

    assert active.value is sessions[1]
    assert sessions[0].closed
    assert reset_paths == [b"1-1:1.0"]
    assert lock_descriptors == [b"1-1:1.0"]
    assert opened == [(b"1-1:1.0", False, 0), (b"1-1:1.0", True, 0)]
    assert active.value.lock_fd == 73


def test_adapter_lock_fails_closed_when_another_client_holds_it(monkeypatch, tmp_path):
    calls = []

    def fake_open(path, flags, mode):
        assert path.parent == tmp_path
        return 73

    def fake_flock(fd, operation):
        assert fd == 73
        raise BlockingIOError

    monkeypatch.setattr(linux, "_LOCK_DIRECTORY", tmp_path)
    monkeypatch.setattr(linux.os, "open", fake_open)
    monkeypatch.setattr(linux.fcntl, "flock", fake_flock)
    monkeypatch.setattr(linux.os, "close", calls.append)

    with pytest.raises(OpenHidBusError, match="another cooperating"):
        linux._acquire_adapter_lock(b"1-2:1.0")
    assert calls == [73]
