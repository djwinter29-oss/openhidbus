# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""HIDAPI-shaped child-process fake for native-isolation tests."""

from time import sleep


class Device:
    def open_path(self, path: bytes) -> None:
        self.path = path

    def get_report_descriptor(self) -> list[int]:
        return [1]

    def get_feature_report(self, report_num: int, max_length: int) -> list[int]:
        if report_num == 0xFF:
            raise RuntimeError("native owner regression")
        if report_num == 0xFE:
            raise OSError("read error")
        if report_num == 0xFD:
            raise RuntimeError(object())
        return [report_num] + [0] * (max_length - 1)

    def send_feature_report(self, data: bytes) -> int:
        return len(data)

    def write(self, data: bytes) -> int:
        return len(data)

    def read(self, max_length: int, timeout_ms: int) -> list[int]:
        sleep(0.2)
        return [1] + [0] * (max_length - 1)

    def close(self) -> None:
        return None


def enumerate(vendor_id: int = 0, product_id: int = 0) -> list[dict[str, object]]:
    return [
        {
            "path": b"ohbp",
            "usage_page": 0xFF4F,
            "usage": 0x4842,
            "bus_type": 1,
            "interface_number": 2,
            "serial_number": "x",
        },
        {"path": b"other", "usage_page": 1, "usage": 6, "serial_number": "y"},
    ]


def device() -> Device:
    return Device()
