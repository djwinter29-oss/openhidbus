"""Feature report discovery behavior through an opened adapter."""

import pytest

from openhidbus.adapter import open_adapter
from openhidbus.errors import SessionMismatchError, TransportError
from tests.transport.fakes import install_fake_hid


def test_open_adapter_normalizes_63_byte_feature_reports(monkeypatch):
    module = install_fake_hid(monkeypatch)
    module.handle.feature_reports_without_id = True
    with open_adapter() as adapter:
        assert adapter.identity.session_id == 42
        assert adapter.i2c_info(0).session_id == 42
        assert adapter.spi_info(0).session_id == 42


def test_session_mismatch_fails_when_bus_info_is_decoded(monkeypatch):
    module = install_fake_hid(monkeypatch)
    i2c_info = bytearray(module.handle.features[0x20])
    i2c_info[4:6] = (43).to_bytes(2, "little")
    module.handle.features[0x20] = bytes(i2c_info)
    with pytest.raises(SessionMismatchError, match="session"):
        open_adapter()
    assert module.handle.closed


def test_session_mismatch_and_close_failure_are_both_preserved(monkeypatch):
    module = install_fake_hid(monkeypatch)
    i2c_info = bytearray(module.handle.features[0x20])
    i2c_info[4:6] = (43).to_bytes(2, "little")
    module.handle.features[0x20] = bytes(i2c_info)
    cleanup = OSError("close failed")

    def fail_close():
        raise cleanup

    monkeypatch.setattr(module.handle, "close", fail_close)
    with pytest.raises(SessionMismatchError, match="session") as caught:
        open_adapter()
    close_error, = caught.value.cleanup_errors
    assert isinstance(close_error, TransportError)
    assert close_error.__cause__ is cleanup


@pytest.mark.parametrize("report_id", [0x20, 0x40])
def test_info_read_failure_is_not_silently_skipped(monkeypatch, report_id):
    module = install_fake_hid(monkeypatch)
    original = module.handle.get_feature_report

    def read(report_num, max_length):
        if report_num == report_id:
            raise OSError("device disconnected")
        return original(report_num, max_length)

    module.handle.get_feature_report = read
    with pytest.raises(TransportError, match=f"0x{report_id:02x}"):
        open_adapter()
    assert module.handle.closed
    assert module.handle.output == []


@pytest.mark.parametrize("report_id", [0x20, 0x40])
def test_invalid_info_fails_when_decoded(monkeypatch, report_id):
    module = install_fake_hid(monkeypatch)
    module.handle.features[report_id] = bytes([report_id]) + bytes(63)
    with open_adapter() as adapter:
        read_info = adapter.i2c_info if report_id == 0x20 else adapter.spi_info
        with pytest.raises(ValueError):
            read_info(0)


def test_malformed_info_report_fails_when_read(monkeypatch):
    module = install_fake_hid(monkeypatch)
    report = module.handle.features[0x20]
    module.handle.features[0x20] = bytes([0x21]) + report[1:]
    with open_adapter() as adapter:
        with pytest.raises(ValueError):
            adapter.i2c_info(0)


@pytest.mark.parametrize(
    ("report_id", "info_method", "unavailable_field"),
    [(0x20, "i2c_info", "unavailable_i2c"), (0x40, "spi_info", "unavailable_spi")],
)
def test_information_refresh_recovers_invalid_snapshot(
    monkeypatch, report_id, info_method, unavailable_field
):
    module = install_fake_hid(monkeypatch)
    original = module.handle.features[report_id]
    with open_adapter() as adapter:
        before = adapter.status
        invalid = bytearray(original)
        invalid[1] = 0xFF
        module.handle.features[report_id] = bytes(invalid)

        assert adapter.feature_report(report_id) == bytes(invalid)
        with pytest.raises(ValueError, match="no valid INFO snapshot"):
            getattr(adapter, info_method)(0)
        assert getattr(adapter.status, unavailable_field) == (0,)
        assert getattr(before, unavailable_field) == ()

        module.handle.features[report_id] = original
        refreshed = adapter.refresh()
        assert getattr(adapter, info_method)(0).session_id == adapter.identity.session_id
        assert getattr(refreshed, unavailable_field) == ()
        assert module.handle.output == []
