# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Validate OHBP HID report declarations before channel Output."""

from dataclasses import dataclass, field

from openhidbus.codecs import DeviceIdentity
from openhidbus.errors import TransportError


@dataclass
class _DescriptorState:
    page: int = 0
    report_size: int = 0
    report_count: int = 0
    report_id: int = 0
    global_stack: list[tuple[int, int, int, int]] = field(default_factory=list)
    usage: tuple[int, int] | None = None
    collection_open: bool = False
    applications: int = 0
    reports: dict[tuple[int, int], int] = field(default_factory=dict)

    def consume(self, kind: int, tag: int, value: int, length: int) -> None:
        if kind == 1:
            self._global_item(tag, value)
        elif kind == 2:
            self._local_item(tag, value, length)
        elif kind == 0:
            self._main_item(tag, value)
        else:
            raise TransportError("unsupported HID descriptor item")

    def _global_item(self, tag: int, value: int) -> None:
        if tag == 0:
            self.page = value
        elif tag == 7:
            self.report_size = value
        elif tag == 8:
            self.report_id = value
        elif tag == 9:
            self.report_count = value
        elif tag == 10:
            if len(self.global_stack) >= 8:
                raise TransportError("HID global stack exceeds limit")
            self.global_stack.append(
                (self.page, self.report_size, self.report_count, self.report_id)
            )
        elif tag == 11:
            if not self.global_stack:
                raise TransportError("invalid HID global pop")
            self.page, self.report_size, self.report_count, self.report_id = self.global_stack.pop()

    def _local_item(self, tag: int, value: int, length: int) -> None:
        if tag != 0 or self.usage is not None:
            raise TransportError("unsupported HID local item")
        self.usage = (value >> 16, value & 0xFFFF) if length == 4 else (self.page, value)

    def _main_item(self, tag: int, value: int) -> None:
        if tag == 10:
            if self.collection_open or value != 1 or self.usage != (0xFF4F, 0x4842):
                raise TransportError("invalid HID application collection")
            self.collection_open = True
            self.applications += 1
        elif tag == 12:
            if not self.collection_open:
                raise TransportError("invalid HID collection end")
            self.collection_open = False
        elif tag in (8, 9, 11):
            self._report_declaration(tag, value)
        else:
            raise TransportError("unsupported HID main item")
        self.usage = None

    def _report_declaration(self, tag: int, value: int) -> None:
        key = (tag, self.report_id)
        if (
            not self.collection_open
            or not 1 <= self.report_id <= 0xFF
            or key in self.reports
            or self.usage is None
            or self.usage[0] != 0xFF4F
            or self.report_size != 8
            or self.report_count != 63
            or value & 3 != 2
        ):
            raise TransportError("invalid HID report declaration")
        self.reports[key] = self.usage[1]

    def validate_complete(self) -> dict[tuple[int, int], int]:
        if (
            self.collection_open
            or self.global_stack
            or self.applications != 1
            or self.usage is not None
            or self.reports.get((11, 1)) != 4
        ):
            raise TransportError("incomplete HID report descriptor")
        return self.reports


def _read_item(raw: bytes, offset: int) -> tuple[int, int, int, int, int]:
    prefix = raw[offset]
    offset += 1
    if prefix == 0xFE:
        raise TransportError("unsupported HID long item")
    length = (0, 1, 2, 4)[prefix & 3]
    if offset + length > len(raw):
        raise TransportError("truncated HID descriptor item")
    value = int.from_bytes(raw[offset : offset + length], "little")
    kind, tag = (prefix >> 2) & 3, prefix >> 4
    return kind, tag, value, length, offset + length


def read_report_declarations(raw: bytes) -> dict[tuple[int, int], int]:
    """Inspect the supported byte-field descriptor profile before Identity."""
    if not raw or len(raw) >= 4096:
        raise TransportError("empty or potentially truncated HID report descriptor")
    state = _DescriptorState()
    offset = 0
    while offset < len(raw):
        kind, tag, value, length, offset = _read_item(raw, offset)
        state.consume(kind, tag, value, length)
    return state.validate_complete()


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
                f"{report_name} has usage 0x{actual_usage:02x}; expected 0x{expected_usage:02x}"
            )
        raise TransportError(f"HID report declarations do not match Device Identity: {detail}")
