# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Independent read-only Linux hidraw Feature-report access."""

from __future__ import annotations

import os
import sys

from openhidbus.backends.hidapi import _REPORT_SIZE, linux_hidraw_path
from openhidbus.errors import TransportError, UnsupportedOperationError


def _hidio_get_feature_request(length: int) -> int:
    return (3 << 30) | (length << 16) | (ord("H") << 8) | 0x07


class LinuxHidrawFeatureReader:
    """Own a separate hidraw descriptor used only for Feature reads."""

    def __init__(self, path: bytes) -> None:
        if sys.platform != "linux":
            raise UnsupportedOperationError(
                "independent hidraw access requires Linux"
            )
        hidraw_path = linux_hidraw_path(path)
        try:
            self._fd: int | None = os.open(
                hidraw_path, os.O_RDONLY | os.O_CLOEXEC
            )
        except OSError as exc:
            raise TransportError(
                "failed to open independent Linux hidraw Feature reader"
            ) from exc

    def get_feature_report(
        self, report_num: int, max_length: int
    ) -> bytearray:
        if (
            isinstance(report_num, bool)
            or not isinstance(report_num, int)
            or not 1 <= report_num <= 0xFF
        ):
            raise ValueError("invalid Feature report ID")
        if max_length != _REPORT_SIZE:
            raise ValueError("invalid Feature report length")
        fd = self._fd
        if fd is None:
            raise OSError("Linux hidraw Feature reader is closed")
        if sys.platform != "linux":
            raise UnsupportedOperationError(
                "independent hidraw access requires Linux"
            )
        import fcntl

        report = bytearray(_REPORT_SIZE)
        report[0] = report_num
        try:
            result = fcntl.ioctl(
                fd,
                _hidio_get_feature_request(_REPORT_SIZE),
                report,
                True,
            )
        except OSError as exc:
            raise TransportError(
                f"Linux hidraw Feature read 0x{report_num:02x} failed"
            ) from exc
        if result != _REPORT_SIZE:
            raise TransportError(
                "Linux hidraw Feature read returned an unexpected report length"
            )
        return report

    def close(self) -> None:
        fd = self._fd
        if fd is None:
            return
        self._fd = None
        try:
            os.close(fd)
        except OSError as exc:
            raise TransportError(
                "failed to close independent Linux hidraw Feature reader"
            ) from exc
