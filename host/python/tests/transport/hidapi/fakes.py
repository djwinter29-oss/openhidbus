"""Hardware-free HIDAPI device and module doubles."""

import sys
from types import ModuleType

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
