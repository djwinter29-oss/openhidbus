# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
"""OHBP Feature-report validation above the raw HIDAPI adapter."""

from openhidbus.adapter.runtime.api import InvalidFeatureReportError
from openhidbus.errors import TransportError
from openhidbus.hid_transport import _HidDevice as HidDevice
from openhidbus.ohbp.codec import normalize_report

_REPORT_SIZE = 64


def read_feature_report(device: HidDevice, report_id: int) -> bytes:
    try:
        raw = bytes(device.get_feature_report(report_id, _REPORT_SIZE))
    except TransportError:
        raise
    except OSError as exc:
        raise TransportError(f"failed to read HID Feature report 0x{report_id:02x}") from exc
    try:
        return normalize_report(raw, report_id)
    except (TransportError, ValueError) as exc:
        raise InvalidFeatureReportError(f"invalid HID Feature report 0x{report_id:02x}") from exc


def read_report_descriptor(device: HidDevice) -> bytes:
    try:
        return bytes(device.get_report_descriptor())
    except TransportError:
        raise
    except AttributeError as exc:
        raise TransportError(
            "HID backend cannot read the report descriptor; hidapi 0.15 or later is required"
        ) from exc
    except (OSError, ValueError, TypeError) as exc:
        raise TransportError("failed to read the HID report descriptor") from exc
