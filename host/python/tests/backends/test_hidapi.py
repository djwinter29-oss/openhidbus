# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Selection behavior through the public adapter entry point."""

import sys

import pytest

from openhidbus.errors import TransportError
from openhidbus.session import open_session
from tests.backends.fakes import install_fake_hid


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


@pytest.mark.parametrize("path", [b"1-1:1.0", b"/dev/hidraw0"])
def test_zero_usage_interfaces_are_not_candidates(monkeypatch, path):
    module = install_fake_hid(monkeypatch, (path,))
    module.enumerate = lambda vendor_id=0, product_id=0: [
        {"path": path, "usage_page": 0, "usage": 0}
    ]
    with pytest.raises(ValueError, match="no OHBP HID interfaces"):
        open_session()
    assert not module.opened


@pytest.mark.parametrize(
    ("platform", "expected"), [("linux", "hidraw"), ("win32", "hid")]
)
def test_load_hid_prefers_hidapi_hidraw_backend_on_linux(
    monkeypatch, platform, expected
):
    from types import ModuleType, SimpleNamespace

    from openhidbus.session import connection

    for name in ("hid", "hidraw"):
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    monkeypatch.setattr(connection, "sys", SimpleNamespace(platform=platform))
    assert connection._load_hid().__name__ == expected


def test_load_hid_falls_back_without_hidraw_module(monkeypatch):
    from types import ModuleType, SimpleNamespace

    from openhidbus.session import connection

    monkeypatch.setitem(sys.modules, "hid", ModuleType("hid"))
    monkeypatch.setitem(sys.modules, "hidraw", None)
    monkeypatch.setattr(connection, "sys", SimpleNamespace(platform="linux"))
    assert connection._load_hid().__name__ == "hid"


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
