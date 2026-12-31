# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""HIDAPI device selection and Feature report access."""

import json
import os
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Protocol

from openhidbus.codecs import normalize_report
from openhidbus.errors import NotFoundError, OpenHidBusError, TransportError

_USAGE_PAGE = 0xFF4F
_USAGE = 0x4842
_BUS_TYPE_UNKNOWN = 0
_BUS_TYPE_USB = 1
_REPORT_SIZE = 64


class InvalidFeatureReportError(TransportError):
    """A Feature report has an invalid canonical length or ID."""


class HidFeatureDevice(Protocol):
    def get_feature_report(self, report_num: int, max_length: int) -> Iterable[int]: ...

    def close(self) -> None: ...


class HidDevice(HidFeatureDevice, Protocol):
    @property
    def supports_output_input_initiation_ordering(self) -> bool:
        """Whether Input observation is ordered with actual Output initiation."""
        ...

    @property
    def supports_clean_traffic_boundary(self) -> bool:
        """Whether each handle excludes old traffic and establishes channel sequence history."""
        ...

    def open_path(self, path: bytes) -> None: ...

    def get_report_descriptor(self) -> Iterable[int]: ...

    def send_feature_report(self, data: bytes) -> int: ...

    def write(self, data: bytes) -> int: ...

    def read(self, max_length: int, timeout_ms: int = 0) -> Iterable[int]: ...


class HidEnumerator(Protocol):
    def enumerate(self, vendor_id: int = 0, product_id: int = 0) -> list[Mapping[str, object]]: ...


class HidModule(HidEnumerator, Protocol):
    def device(self) -> HidDevice: ...


@dataclass(frozen=True)
class Candidate:
    path: bytes
    bus_type: int | None = None
    interface_number: int | None = None

    @property
    def selector(self) -> str:
        try:
            path = os.fsdecode(self.path)
            if os.fsencode(path) != self.path:
                raise ValueError("path does not round-trip")
        except (UnicodeError, ValueError) as exc:
            raise TransportError("HID backend path cannot be represented without loss") from exc
        return path


def _candidate_path(value: object) -> bytes | None:
    if isinstance(value, bytes):
        return value or None
    if isinstance(value, str):
        return os.fsencode(value) or None
    return None


def enumerate_candidates(hid_module: HidEnumerator) -> list[Candidate]:
    candidates = []
    try:
        entries = hid_module.enumerate(0, 0)
    except OpenHidBusError:
        raise
    except OSError as exc:
        raise TransportError(f"failed to enumerate HID interfaces: {exc}") from exc
    for entry in entries:
        path = _candidate_path(entry.get("path"))
        if path is None:
            continue
        usage_page, usage = entry.get("usage_page"), entry.get("usage")
        if (usage_page, usage) == (_USAGE_PAGE, _USAGE):
            bus_type = _optional_integer(entry, "bus_type", -1)
            interface_number = _optional_integer(entry, "interface_number", -1)
            if bus_type not in (None, _BUS_TYPE_UNKNOWN, _BUS_TYPE_USB):
                continue
            candidates.append(Candidate(path, bus_type, interface_number))
    return candidates


def _optional_integer(entry: Mapping[str, object], name: str, minimum: int) -> int | None:
    value = entry.get(name)
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= 0xFFFF:
        raise TransportError(f"HID enumeration returned an invalid {name}")
    return value


def select_candidate(candidates: list[Candidate], selector: str | None) -> Candidate:
    if selector is not None:
        matches = [candidate for candidate in candidates if candidate.selector == selector]
        if len(matches) == 1:
            return matches[0]
        raise NotFoundError("selected OHBP HID interface was not found")
    if len(candidates) == 1:
        _ = candidates[0].selector  # reject a path that cannot be represented
        return candidates[0]
    if not candidates:
        raise NotFoundError("no OHBP HID interfaces were found")
    selectors = ", ".join(json.dumps(candidate.selector) for candidate in candidates)
    raise ValueError(
        f"multiple OHBP adapters found; select one with --device or adapter= ({selectors})"
    )


def read_feature_report(device: HidFeatureDevice, report_id: int) -> bytes:
    return read_feature_report_from(device.get_feature_report, report_id)


def read_feature_report_from(reader: Callable[[int, int], Iterable[int]], report_id: int) -> bytes:
    try:
        raw = bytes(reader(report_id, _REPORT_SIZE))
    except TransportError:
        raise
    except OSError as exc:
        raise TransportError(f"failed to read HID Feature report 0x{report_id:02x}") from exc
    try:
        return normalize_report(raw, report_id)
    except TransportError as exc:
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
