# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""HIDAPI device selection and Feature report access."""

import json
import logging
import os
import re
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from openhidbus.codecs import normalize_report
from openhidbus.errors import TransportError, UnsupportedOperationError

_USAGE_PAGE = 0xFF4F
_USAGE = 0x4842
_REPORT_SIZE = 64
_LINUX_USB_SYSFS = Path("/sys/bus/usb/devices")
_LINUX_HIDRAW_SYSFS = Path("/sys/class/hidraw")
_LINUX_INTERFACE = re.compile(rb"[0-9]+-[0-9]+(?:\.[0-9]+)*:[0-9]+\.[0-9]+")
_LINUX_HIDRAW = re.compile(rb"/dev/(hidraw[0-9]+)")
_logger = logging.getLogger(__name__)


class InvalidFeatureReportError(TransportError):
    """A Feature report has an invalid canonical length or ID."""


class HidFeatureDevice(Protocol):
    def get_feature_report(
        self, report_num: int, max_length: int
    ) -> Iterable[int]: ...

    def close(self) -> None: ...


class HidDevice(HidFeatureDevice, Protocol):
    def open_path(self, path: bytes) -> None: ...

    def get_report_descriptor(self) -> Iterable[int]: ...

    def send_feature_report(self, data: bytes) -> int: ...

    def write(self, data: bytes) -> int: ...

    def read(self, max_length: int, timeout_ms: int = 0) -> Iterable[int]: ...


class HidModule(Protocol):
    def enumerate(
        self, vendor_id: int = 0, product_id: int = 0
    ) -> list[Mapping[str, object]]: ...

    def device(self) -> HidDevice: ...


@dataclass(frozen=True)
class Candidate:
    path: bytes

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


def _has_ohbp_application(descriptor: bytes) -> bool:
    page = 0
    page_stack: list[int] = []
    usage: tuple[int, int] | None = None
    depth = 0
    applications: list[tuple[int, int] | None] = []
    offset = 0
    while offset < len(descriptor):
        prefix = descriptor[offset]
        offset += 1
        if prefix == 0xFE:
            return False
        size = (0, 1, 2, 4)[prefix & 3]
        if offset + size > len(descriptor):
            return False
        value = int.from_bytes(descriptor[offset:offset + size], "little")
        offset += size
        item_type = (prefix >> 2) & 3
        tag = prefix >> 4
        if item_type == 1:
            if tag == 0:
                page = value
            elif tag == 10:
                page_stack.append(page)
            elif tag == 11:
                if not page_stack:
                    return False
                page = page_stack.pop()
        elif item_type == 2 and tag == 0 and usage is None:
            usage = (value >> 16, value & 0xFFFF) if size == 4 else (page, value)
        elif item_type == 0:
            if tag == 10:
                if size == 0:
                    return False
                if value == 1:
                    applications.append(usage)
                depth += 1
            elif tag == 12:
                if depth == 0:
                    return False
                depth -= 1
            usage = None
    return depth == 0 and not page_stack and applications == [(_USAGE_PAGE, _USAGE)]


def _linux_descriptor_matches(path: bytes) -> bool:
    if sys.platform != "linux" or not _LINUX_INTERFACE.fullmatch(path):
        return False
    interface = _LINUX_USB_SYSFS / os.fsdecode(path)
    try:
        descriptors = list(interface.glob("*/report_descriptor"))
        if len(descriptors) != 1:
            return False
        with descriptors[0].open("rb") as descriptor_file:
            descriptor = descriptor_file.read(4097)
    except OSError as exc:
        _logger.warning("Cannot read HID descriptor for %s: %s", os.fsdecode(path), exc)
        return False
    return len(descriptor) <= 4096 and _has_ohbp_application(descriptor)


def validate_usb_interface(path: bytes) -> None:
    """Validate Linux USB properties when the HID path maps to sysfs."""
    if sys.platform != "linux":
        raise UnsupportedOperationError("USB interface validation is unavailable on this platform")
    try:
        if _LINUX_INTERFACE.fullmatch(path):
            interface = (_LINUX_USB_SYSFS / os.fsdecode(path)).resolve(strict=True)
        else:
            match = _LINUX_HIDRAW.fullmatch(path)
            if match is None:
                raise UnsupportedOperationError(
                    "cannot map the selected HID path to a USB interface"
                )
            hid_device = (
                _LINUX_HIDRAW_SYSFS / os.fsdecode(match.group(1)) / "device"
            ).resolve(strict=True)
            parent_interface = next(
                (parent for parent in (hid_device, *hid_device.parents)
                 if _LINUX_INTERFACE.fullmatch(os.fsencode(parent.name))),
                None,
            )
            if parent_interface is None:
                raise UnsupportedOperationError("cannot map HID path to a USB interface")
            interface = parent_interface

        def hex_value(directory: Path, name: str) -> int:
            return int((directory / name).read_text(encoding="ascii").strip(), 16)

        properties = (
            hex_value(interface, "bInterfaceClass"),
            hex_value(interface, "bInterfaceSubClass"),
            hex_value(interface, "bInterfaceProtocol"),
            hex_value(interface, "bNumEndpoints"),
        )
        if properties != (3, 0, 0, 2):
            raise TransportError("USB interface properties do not match OHBP")
        speed = (interface.parent / "speed").read_text(encoding="ascii").strip()
        if speed in ("12", "12.0"):
            maximum_interval = 1
        elif speed in ("480", "480.0"):
            maximum_interval = 4
        else:
            raise TransportError("USB device speed does not match OHBP")
        endpoints = list(interface.glob("ep_*"))
        if len(endpoints) != 2:
            raise TransportError("USB interface must expose exactly two endpoints")
        addresses = set()
        for endpoint in endpoints:
            address = hex_value(endpoint, "bEndpointAddress")
            attributes = hex_value(endpoint, "bmAttributes")
            packet_size = hex_value(endpoint, "wMaxPacketSize")
            interval = hex_value(endpoint, "bInterval")
            if (
                address & 0x70
                or not address & 0x0F
                or address > 0xFF
                or attributes & 0x03 != 0x03
                or packet_size != 64
                or not 1 <= interval <= maximum_interval
            ):
                raise TransportError("USB endpoint properties do not match OHBP")
            addresses.add(address & 0x80)
        if addresses != {0, 0x80}:
            raise TransportError("USB interface needs one interrupt IN and one interrupt OUT")
    except (OSError, ValueError, UnicodeError) as exc:
        raise TransportError("cannot validate USB interface and endpoint properties") from exc


def linux_hidraw_path(path: bytes) -> Path:
    """Resolve the selected Linux USB HID interface to its hidraw node."""
    if sys.platform != "linux":
        raise UnsupportedOperationError("independent hidraw access requires Linux")
    if _LINUX_HIDRAW.fullmatch(path):
        return Path(os.fsdecode(path))
    if not _LINUX_INTERFACE.fullmatch(path):
        raise UnsupportedOperationError(
            "cannot map the selected HID path to a Linux USB interface"
        )
    try:
        interface = (_LINUX_USB_SYSFS / os.fsdecode(path)).resolve(strict=True)
        matches = []
        for entry in _LINUX_HIDRAW_SYSFS.glob("hidraw[0-9]*"):
            if not _LINUX_HIDRAW.fullmatch(
                os.fsencode(f"/dev/{entry.name}")
            ):
                continue
            hid_device = (entry / "device").resolve(strict=True)
            if interface in (hid_device, *hid_device.parents):
                matches.append(Path("/dev") / entry.name)
    except OSError as exc:
        raise TransportError("cannot map USB interface to a hidraw node") from exc
    if len(matches) != 1:
        raise TransportError(
            "selected USB interface does not map to exactly one hidraw node"
        )
    return matches[0]


def enumerate_candidates(hid_module: HidModule) -> list[Candidate]:
    candidates = []
    try:
        entries = hid_module.enumerate(0, 0)
    except OSError as exc:
        raise TransportError("failed to enumerate HID interfaces") from exc
    for entry in entries:
        path = _candidate_path(entry.get("path"))
        if path is None:
            continue
        usage_page, usage = entry.get("usage_page"), entry.get("usage")
        if (usage_page, usage) == (_USAGE_PAGE, _USAGE) or (
            (usage_page, usage) == (0, 0) and _linux_descriptor_matches(path)
        ):
            candidates.append(Candidate(path))
    return candidates


def select_candidate(
    candidates: list[Candidate], selector: str | None
) -> Candidate:
    if selector is not None:
        matches = [candidate for candidate in candidates if candidate.selector == selector]
        if len(matches) == 1:
            return matches[0]
        raise ValueError("selected OHBP HID interface was not found")
    if len(candidates) == 1:
        candidates[0].selector
        return candidates[0]
    if not candidates:
        raise ValueError("no OHBP HID interfaces were found")
    selectors = ", ".join(json.dumps(candidate.selector) for candidate in candidates)
    raise ValueError(
        f"multiple OHBP adapters found; select one with --device ({selectors})"
    )


def read_feature_report(device: HidFeatureDevice, report_id: int) -> bytes:
    return read_feature_report_from(device.get_feature_report, report_id)


def read_feature_report_from(
    reader: Callable[[int, int], Iterable[int]], report_id: int
) -> bytes:
    try:
        raw = bytes(reader(report_id, _REPORT_SIZE))
    except OSError as exc:
        raise TransportError(
            f"failed to read HID Feature report 0x{report_id:02x}"
        ) from exc
    try:
        return normalize_report(raw, report_id)
    except TransportError as exc:
        raise InvalidFeatureReportError(
            f"invalid HID Feature report 0x{report_id:02x}"
        ) from exc


def read_report_descriptor(device: HidDevice) -> bytes:
    try:
        return bytes(device.get_report_descriptor())
    except AttributeError as exc:
        raise TransportError("HID backend cannot read the report descriptor") from exc
    except (OSError, ValueError, TypeError) as exc:
        raise TransportError("failed to read the HID report descriptor") from exc
