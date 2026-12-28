"""Linux direct USB reset path validation without hardware access."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from openhidbus.backends.hidapi import Candidate
from openhidbus.errors import OpenHidBusError
from openhidbus.session import connection as session
from tests.backends.fakes import install_fake_hid

if sys.platform == "linux":
    from openhidbus.session import linux_reset as linux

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


def test_direct_open_resets_once_and_requires_changed_session_id(monkeypatch):
    module = install_fake_hid(monkeypatch)
    module.enumerate = lambda vendor_id=0, product_id=0: [
        {"path": b"1-1:1.0", "usage_page": 0xFF4F, "usage": 0x4842}
    ]
    reset_paths = []
    monkeypatch.setattr(
        linux, "_reset_usb_device", lambda path: reset_paths.append(path)
    )
    sessions = [
        SimpleNamespace(identity=SimpleNamespace(session_id=42), closed=False),
        SimpleNamespace(identity=SimpleNamespace(session_id=43)),
    ]

    class OpenedAdapter:
        def __init__(self, value):
            self.value = value
            self.identity = value.identity

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            self.value.closed = True

    opened = []

    def fake_open_candidate(hid_module, candidate, *, bus_io=False):
        opened.append((candidate.path, bus_io))
        value = sessions[1] if bus_io else sessions[0]
        return OpenedAdapter(value)

    monkeypatch.setattr(session, "_open_candidate", fake_open_candidate)
    active = linux.open_direct_session(module, Candidate(b"1-1:1.0"))

    assert active.value is sessions[1]
    assert sessions[0].closed
    assert reset_paths == [b"1-1:1.0"]
    assert opened == [(b"1-1:1.0", False), (b"1-1:1.0", True)]


def test_direct_open_closes_previous_session_if_usb_reset_fails(monkeypatch):
    previous = SimpleNamespace(
        identity=SimpleNamespace(session_id=42), closed=False
    )
    class OpenedAdapter:
        identity = previous.identity

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            previous.closed = True

    def fail_reset(path):
        raise OpenHidBusError("reset failed")

    monkeypatch.setattr(session, "_open_candidate", lambda *args, **kwargs: OpenedAdapter())
    monkeypatch.setattr(linux, "_reset_usb_device", fail_reset)

    with pytest.raises(OpenHidBusError, match="reset failed"):
        linux.open_direct_session(object(), Candidate(b"1-1:1.0"))

    assert previous.closed


def test_direct_open_rejects_unchanged_session(monkeypatch):
    now = iter((0.0, 0.1, 2.0))
    closed = []

    class OpenedAdapter:
        identity = SimpleNamespace(session_id=42)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            closed.append("previous")

        def close(self):
            closed.append("active")

    module = install_fake_hid(monkeypatch)
    monkeypatch.setattr(linux, "_reset_usb_device", lambda path: None)
    monkeypatch.setattr(linux, "enumerate_candidates", lambda hid: [Candidate(b"1-1:1.0")])
    monkeypatch.setattr(linux.time, "clock_gettime", lambda clock: next(now))
    monkeypatch.setattr(linux.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(
        session, "_open_candidate",
        lambda *args, **kwargs: OpenedAdapter(),
    )

    with pytest.raises(OpenHidBusError, match="new session") as caught:
        linux.open_direct_session(
            module, Candidate(b"1-1:1.0"), timeout_seconds=1
        )

    assert isinstance(caught.value.__cause__, OpenHidBusError)
    assert "previous session ID" in str(caught.value.__cause__)
    assert closed == ["previous", "active"]
