# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Conservative validation of HID report declarations before channel Output."""

from openhidbus.codecs import DeviceIdentity
from openhidbus.errors import TransportError


def read_report_declarations(raw: bytes) -> dict[tuple[int, int], int]:  # noqa: C901 - one linear HID item walk
    """Inspect the supported byte-field descriptor profile before Identity."""
    if not raw or len(raw) >= 4096:
        raise TransportError("empty or potentially truncated HID report descriptor")
    reports: dict[tuple[int, int], int] = {}
    page = report_size = report_count = report_id = 0
    global_stack: list[tuple[int, int, int, int]] = []
    usage: tuple[int, int] | None = None
    applications = depth = offset = 0
    while offset < len(raw):
        prefix = raw[offset]
        offset += 1
        if prefix == 0xFE:
            raise TransportError("unsupported HID long item")
        length = (0, 1, 2, 4)[prefix & 3]
        if offset + length > len(raw):
            raise TransportError("truncated HID descriptor item")
        value = int.from_bytes(raw[offset:offset + length], "little")
        offset += length
        kind, tag = (prefix >> 2) & 3, prefix >> 4
        if kind == 1:
            if tag == 0:
                page = value
            elif tag == 7:
                report_size = value
            elif tag == 8:
                report_id = value
            elif tag == 9:
                report_count = value
            elif tag == 10:
                if len(global_stack) >= 8:
                    raise TransportError("HID global stack exceeds limit")
                global_stack.append((page, report_size, report_count, report_id))
            elif tag == 11:
                if not global_stack:
                    raise TransportError("invalid HID global pop")
                page, report_size, report_count, report_id = global_stack.pop()
        elif kind == 2:
            if tag != 0 or usage is not None:
                raise TransportError("unsupported HID local item")
            usage = (value >> 16, value & 0xFFFF) if length == 4 else (page, value)
        elif kind == 0:
            if tag == 10:
                if depth or value != 1 or usage != (0xFF4F, 0x4842):
                    raise TransportError("invalid HID application collection")
                depth = 1
                applications += 1
            elif tag == 12:
                if depth != 1:
                    raise TransportError("invalid HID collection end")
                depth = 0
            elif tag in (8, 9, 11):
                key = (tag, report_id)
                if (
                    depth != 1
                    or not 1 <= report_id <= 0xFF
                    or key in reports
                    or usage is None
                    or usage[0] != 0xFF4F
                    or report_size != 8
                    or report_count != 63
                    or value & 3 != 2
                ):
                    raise TransportError("invalid HID report declaration")
                reports[key] = usage[1]
            else:
                raise TransportError("unsupported HID main item")
            usage = None
        else:
            raise TransportError("unsupported HID descriptor item")
    if (
        depth or global_stack or applications != 1 or usage is not None
        or reports.get((11, 1)) != 4
    ):
        raise TransportError("incomplete HID report descriptor")
    return reports


def validate_report_declarations(
    reports: dict[tuple[int, int], int], identity: DeviceIdentity
) -> None:
    """Compare report declarations with the validated channel counts."""
    expected: dict[tuple[int, int], int] = {(11, 1): 4, (11, 2): 7}
    for channel in range(identity.i2c_count):
        expected[(11, 0x20 + 2 * channel)] = 5
        expected[(9, 0x21 + 2 * channel)] = 2
        expected[(8, 0x21 + 2 * channel)] = 3
    for channel in range(identity.spi_count):
        expected[(11, 0x40 + 2 * channel)] = 6
        expected[(9, 0x41 + 2 * channel)] = 2
        expected[(8, 0x41 + 2 * channel)] = 3
    for report_type, report_id in sorted(reports.keys() | expected.keys()):
        key = (report_type, report_id)
        actual_usage = reports.get(key)
        expected_usage = expected.get(key)
        if actual_usage == expected_usage:
            continue
        type_name = {8: "Input", 9: "Output", 11: "Feature"}.get(
            report_type, f"type 0x{report_type:02x}"
        )
        report_name = f"{type_name} report 0x{report_id:02x}"
        if actual_usage is None:
            detail = f"missing {report_name}"
        elif expected_usage is None:
            detail = f"unexpected {report_name}"
        else:
            detail = (
                f"{report_name} has usage 0x{actual_usage:02x}; "
                f"expected 0x{expected_usage:02x}"
            )
        raise TransportError(f"HID report declarations do not match Device Identity: {detail}")
