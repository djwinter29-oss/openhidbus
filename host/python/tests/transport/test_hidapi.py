import sys
from types import ModuleType

import pytest

from openhidbus.cli.app import main
from openhidbus.errors import OpenHidBusError, TransportError, UnsupportedOperationError
from openhidbus.transport.hidapi import open_adapter
from tests.protocol.fixtures import identity_report, i2c_info_report, spi_info_report


class FakeHidDevice:
    def __init__(self):
        self.path = None
        self.closed = False
        self.output = []
        self.feature_reports_without_id = False
        identity = identity_report()
        i2c_info = bytearray(i2c_info_report())
        spi_info = bytearray(spi_info_report())
        spi_info[1] = 3
        self.features = {
            0x01: identity,
            0x02: bytes((0x02, 0)) + bytes(62),
            0x20: bytes(i2c_info),
            0x22: bytes((0x22,)) + bytes(i2c_info[1:]),
            0x40: bytes(spi_info),
        }

    def open_path(self, path):
        self.path = path

    def get_feature_report(self, report_num, max_length):
        report = self.features[report_num]
        assert len(report) == max_length
        if self.feature_reports_without_id:
            return list(report[1:])
        return list(report)

    def write(self, data):
        self.output.append(bytes(data))
        return len(data)

    def close(self):
        self.closed = True


class FakeHidModule(ModuleType):
    def __init__(self, devices):
        super().__init__("hid")
        self.devices = devices
        self.handle = FakeHidDevice()
        self.opened = []

    def enumerate(self, vendor_id=0, product_id=0):
        return [
            {
                "path": path,
                "usage_page": 0xFF4F,
                "usage": 0x4842,
            }
            for path in self.devices
        ]

    def device(self):
        self.opened.append(self.handle)
        return self.handle


def install_fake_hid(monkeypatch, paths=(b"hid-path-0",)):
    module = FakeHidModule(paths)
    monkeypatch.setitem(sys.modules, "hid", module)
    return module


def test_open_adapter_selects_single_hidapi_interface_and_decodes_identity(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        assert adapter.identity.session_id == 42
        assert adapter.identity.i2c_count == 2
        assert adapter.identity.spi_count == 1
        assert adapter.selector == "path:6869642d706174682d30"
        assert module.handle.path == b"hid-path-0"
    assert module.handle.closed


def test_open_adapter_normalizes_63_byte_feature_reports(monkeypatch):
    module = install_fake_hid(monkeypatch)
    module.handle.feature_reports_without_id = True
    with open_adapter() as adapter:
        assert adapter.identity.session_id == 42
        assert adapter.i2c_info(0).session_id == 42
        assert adapter.spi_info(0).session_id == 42


def test_session_mismatch_closes_interface_and_fails_discovery(monkeypatch):
    module = install_fake_hid(monkeypatch)
    i2c_info = bytearray(module.handle.features[0x20])
    i2c_info[4:6] = (43).to_bytes(2, "little")
    module.handle.features[0x20] = bytes(i2c_info)
    with pytest.raises(OpenHidBusError, match="session changed"):
        open_adapter()
    assert module.handle.closed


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
def test_invalid_info_is_skipped_with_diagnostic(monkeypatch, caplog, report_id):
    module = install_fake_hid(monkeypatch)
    module.handle.features[report_id] = bytes([report_id]) + bytes(63)
    with open_adapter() as adapter:
        if report_id == 0x20:
            assert adapter.i2c_info(1).session_id == 42
        else:
            assert adapter.i2c_info(0).session_id == 42
    assert f"0x{report_id:02x}" in caplog.text


def test_malformed_info_report_is_skipped_with_diagnostic(monkeypatch, caplog):
    module = install_fake_hid(monkeypatch)
    report = module.handle.features[0x20]
    module.handle.features[0x20] = bytes([0x21]) + report[1:]
    with open_adapter() as adapter:
        assert adapter.i2c_info(1).session_id == 42
    assert "0x20" in caplog.text


def test_info_lookup_rejects_bool_and_negative_channel(monkeypatch):
    install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        with pytest.raises(ValueError, match="invalid I2C channel"):
            adapter.i2c_info(True)
        with pytest.raises(ValueError, match="invalid SPI channel"):
            adapter.spi_info(-1)


def test_multiple_interfaces_require_explicit_path_selection(monkeypatch):
    module = install_fake_hid(monkeypatch, (b"hid-a", b"hid-b"))
    with pytest.raises(ValueError, match="multiple OHBP adapters"):
        open_adapter()
    with open_adapter("path:6869642d61") as adapter:
        assert adapter.selector == "path:6869642d61"
    with pytest.raises(ValueError, match="path:<hex>"):
        open_adapter("6869642d61")
    assert len(module.opened) == 1


def test_i2c_bus_io_fails_closed_without_stale_traffic_proof(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        with pytest.raises(
            UnsupportedOperationError, match="exclusive interface ownership"
        ):
            adapter.i2c_channel(0)
    assert module.handle.output == []


def test_spi_bus_io_fails_closed_without_stale_traffic_proof(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        with pytest.raises(
            UnsupportedOperationError, match="exclusive interface ownership"
        ):
            adapter.spi_channel(0)
    assert module.handle.output == []


def test_no_bus_output_is_sent_before_safe_session_is_established(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        with pytest.raises(UnsupportedOperationError):
            adapter.i2c_channel(0)
        with pytest.raises(UnsupportedOperationError):
            adapter.spi_channel(0)
    assert module.handle.output == []


def test_cli_reports_fail_closed_without_sending_output(monkeypatch, capsys):
    module = install_fake_hid(monkeypatch)
    assert main(["i2cget", "-y", "0", "0x50", "0x10"]) == 1
    assert "HIDAPI discovery is read-only" in capsys.readouterr().err
    assert module.handle.output == []


def test_invalid_or_unrelated_hid_interfaces_are_not_opened(monkeypatch):
    module = install_fake_hid(monkeypatch, (b"other",))
    module.enumerate = lambda vendor_id=0, product_id=0: [
        {"path": b"other", "usage_page": 1, "usage": 2}
    ]
    with pytest.raises(ValueError, match="no OHBP HID interfaces"):
        open_adapter()
    assert not module.opened


def test_missing_hidapi_extra_has_an_install_hint(monkeypatch):
    monkeypatch.setitem(sys.modules, "hid", None)
    with pytest.raises(UnsupportedOperationError, match=r"openhidbus\[hid\]"):
        open_adapter()
