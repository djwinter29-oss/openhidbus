"""Selection behavior through the public adapter entry point."""

import pytest

from openhidbus.errors import TransportError
from openhidbus.transport.hidapi import open_adapter

from .fakes import install_fake_hid


def test_multiple_interfaces_require_explicit_path_selection(monkeypatch):
    module = install_fake_hid(monkeypatch, (b"hid-a", b"hid-b"))
    with pytest.raises(ValueError, match="multiple OHBP adapters"):
        open_adapter()
    with open_adapter("path:6869642d61") as adapter:
        assert adapter.selector == "path:6869642d61"
    with pytest.raises(ValueError, match="path:<hex>"):
        open_adapter("6869642d61")
    assert len(module.opened) == 1


def test_invalid_or_unrelated_hid_interfaces_are_not_opened(monkeypatch):
    module = install_fake_hid(monkeypatch, (b"other",))
    module.enumerate = lambda vendor_id=0, product_id=0: [
        {"path": b"other", "usage_page": 1, "usage": 2}
    ]
    with pytest.raises(ValueError, match="no OHBP HID interfaces"):
        open_adapter()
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
        open_adapter()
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
    with pytest.raises(TransportError, match="open") as caught:
        open_adapter()
    assert caught.value.__cause__ is failure
    close_error, = caught.value.cleanup_errors
    assert isinstance(close_error, TransportError)
    assert close_error.__cause__ is cleanup
