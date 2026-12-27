"""Public HID adapter lifetime and fail-closed behavior."""

import sys

import pytest

from openhidbus.adapter import HidAdapter, open_adapter
from openhidbus.cli.app import main
from openhidbus.errors import TransportError, UnsupportedOperationError
from openhidbus.i2c import open_i2c_channel, read_i2c_info
from openhidbus.spi import open_spi_channel, read_spi_info
from tests.transport.fakes import install_fake_hid


def test_open_adapter_selects_single_hidapi_interface_and_decodes_identity(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        assert isinstance(adapter, HidAdapter)
        assert adapter.identity.session_id == 42
        assert adapter.identity.i2c_count == 2
        assert adapter.identity.spi_count == 1
        assert adapter.selector == "path:6869642d706174682d30"
        assert module.handle.path == b"hid-path-0"
    assert module.handle.closed


def test_info_lookup_rejects_bool_and_negative_channel(monkeypatch):
    install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        with pytest.raises(ValueError, match="invalid I2C channel"):
            read_i2c_info(adapter, True)
        with pytest.raises(ValueError, match="invalid SPI channel"):
            read_spi_info(adapter, -1)


def test_i2c_bus_io_requires_explicit_fresh_session(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        with pytest.raises(
            UnsupportedOperationError, match="reset_usb_on_start=True"
        ):
            open_i2c_channel(adapter, 0)
    assert module.handle.output == []


def test_spi_bus_io_requires_explicit_fresh_session(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        with pytest.raises(
            UnsupportedOperationError, match="reset_usb_on_start=True"
        ):
            open_spi_channel(adapter, 0)
    assert module.handle.output == []


def test_no_bus_output_is_sent_before_safe_session_is_established(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        with pytest.raises(UnsupportedOperationError):
            open_i2c_channel(adapter, 0)
        with pytest.raises(UnsupportedOperationError):
            open_spi_channel(adapter, 0)
    assert module.handle.output == []


def test_cli_reports_fail_closed_without_sending_output(monkeypatch, capsys):
    module = install_fake_hid(monkeypatch)
    assert main(["i2cget", "-y", "0", "0x50", "0x10"]) == 1
    assert "--reset-usb-on-start" in capsys.readouterr().err
    assert module.handle.output == []


def test_missing_hidapi_extra_has_an_install_hint(monkeypatch):
    monkeypatch.setitem(sys.modules, "hid", None)
    with pytest.raises(UnsupportedOperationError, match=r"openhidbus\[hid\]"):
        open_adapter()


def test_close_failure_does_not_mask_active_exception(monkeypatch):
    module = install_fake_hid(monkeypatch)
    adapter = open_adapter()
    failure = ValueError("primary failure")
    cleanup = OSError("close failed")

    def fail_close():
        raise cleanup

    monkeypatch.setattr(module.handle, "close", fail_close)
    with pytest.raises(ValueError) as caught:
        with adapter:
            raise failure
    assert caught.value is failure
    close_error, = caught.value.cleanup_errors
    assert isinstance(close_error, TransportError)
    assert close_error.__cause__ is cleanup


def test_close_failure_without_primary_error_is_raised(monkeypatch):
    module = install_fake_hid(monkeypatch)
    adapter = open_adapter()
    failure = OSError("close failed")

    def fail_close():
        raise failure

    monkeypatch.setattr(module.handle, "close", fail_close)
    with pytest.raises(TransportError, match="close") as caught:
        with adapter:
            pass
    assert caught.value.__cause__ is failure


def test_cleanup_failure_during_discovery_preserves_primary_error(monkeypatch):
    module = install_fake_hid(monkeypatch)
    failure = OSError("read failed")
    cleanup = OSError("close failed")

    def fail_read(*args):
        raise failure

    def fail_close():
        raise cleanup

    monkeypatch.setattr(module.handle, "get_feature_report", fail_read)
    monkeypatch.setattr(module.handle, "close", fail_close)
    with pytest.raises(TransportError, match="Feature report 0x01") as caught:
        open_adapter()
    assert caught.value.__cause__ is failure
    close_error, = caught.value.cleanup_errors
    assert isinstance(close_error, TransportError)
    assert close_error.__cause__ is cleanup


@pytest.mark.parametrize("method", ["open_path", "get_feature_report"])
def test_interrupted_open_or_discovery_closes_device(monkeypatch, method):
    module = install_fake_hid(monkeypatch)
    failure = KeyboardInterrupt()

    def interrupt(*args):
        raise failure

    monkeypatch.setattr(module.handle, method, interrupt)
    with pytest.raises(KeyboardInterrupt) as caught:
        open_adapter()
    assert caught.value is failure
    assert module.handle.closed


def test_interrupted_discovery_preserves_close_failure(monkeypatch):
    module = install_fake_hid(monkeypatch)
    failure = KeyboardInterrupt()
    cleanup = OSError("close failed")

    def interrupt(*args):
        raise failure

    def fail_close():
        raise cleanup

    monkeypatch.setattr(module.handle, "get_feature_report", interrupt)
    monkeypatch.setattr(module.handle, "close", fail_close)
    with pytest.raises(KeyboardInterrupt) as caught:
        open_adapter()
    assert caught.value is failure
    close_error, = caught.value.cleanup_errors
    assert isinstance(close_error, TransportError)
    assert close_error.__cause__ is cleanup
