# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Hardware-free HIDAPI device and module doubles."""

import sys
import time
from types import ModuleType, SimpleNamespace

from openhidbus.backends.hidapi.transport import enumerate_candidates
from tests.fixtures import i2c_info_report, identity_report, spi_info_report


class FakeHidDevice:
    supports_output_input_initiation_ordering = True
    supports_clean_traffic_boundary = True

    def __init__(self):
        self.path = None
        self.closed = False
        self.output = []
        self.feature_output = []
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

    def get_report_descriptor(self):
        descriptor = bytearray.fromhex("06 4f ff 0a 42 48 a1 01 15 00 26 ff 00 75 08")
        reports = [
            (0x01, 0x04, 0xB1),
            (0x02, 0x07, 0xB1),
            (0x20, 0x05, 0xB1),
            (0x21, 0x02, 0x91),
            (0x21, 0x03, 0x81),
            (0x22, 0x05, 0xB1),
            (0x23, 0x02, 0x91),
            (0x23, 0x03, 0x81),
            (0x40, 0x06, 0xB1),
            (0x41, 0x02, 0x91),
            (0x41, 0x03, 0x81),
        ]
        for report_id, usage, tag in reports:
            descriptor.extend((0x85, report_id, 0x09, usage, 0x95, 0x3F, tag, 0x02))
        descriptor.append(0xC0)
        return descriptor

    def get_feature_report(self, report_num, max_length):
        report = self.features[report_num]
        assert len(report) == max_length
        if self.feature_reports_without_id:
            return list(report[1:])
        return list(report)

    def write(self, data):
        self.output.append(bytes(data))
        return len(data)

    def send_feature_report(self, data):
        self.feature_output.append(bytes(data))
        if data[0:2] == bytes((0x02, 0x01)):
            identity = bytearray(self.features[0x01])
            identity[6:8] = (43).to_bytes(2, "little")
            self.features[0x01] = bytes(identity)
            for report_id in (0x20, 0x22, 0x40):
                report = bytearray(self.features[report_id])
                report[4:6] = (43).to_bytes(2, "little")
                self.features[report_id] = bytes(report)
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
    monkeypatch.setitem(sys.modules, "hidraw", module)
    # An owner process cannot import this in-memory module, so tests that mark
    # it as a native binding enumerate it in-process instead.
    monkeypatch.setattr(
        "openhidbus.backends.hidapi.discovery._enumerate_in_owner",
        lambda name: enumerate_candidates(sys.modules[name]),
    )
    monkeypatch.setattr(
        "openhidbus.backends.hidapi.backend.time",
        SimpleNamespace(
            CLOCK_BOOTTIME=1,
            CLOCK_MONOTONIC_RAW=2,
            clock_gettime=lambda _clock: time.monotonic(),
            get_clock_info=lambda _name: SimpleNamespace(
                implementation="QueryPerformanceCounter()", monotonic=True, adjustable=False
            ),
            perf_counter=time.perf_counter,
        ),
    )
    return module
