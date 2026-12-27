"""HIDAPI device selection and Feature report access."""

import logging
import os
import re
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from openhidbus.errors import TransportError
from openhidbus.transport.protocol import normalize_report

_USAGE_PAGE = 0xFF4F
_USAGE = 0x4842
_REPORT_SIZE = 64
_LINUX_USB_SYSFS = Path("/sys/bus/usb/devices")
_LINUX_INTERFACE = re.compile(rb"[0-9]+-[0-9]+(?:\.[0-9]+)*:[0-9]+\.[0-9]+")
_logger = logging.getLogger(__name__)


class InvalidFeatureReportError(TransportError):
    """A Feature report has an invalid canonical length or ID."""


class HidDevice(Protocol):
    def open_path(self, path: bytes) -> None: ...

    def get_feature_report(
        self, report_num: int, max_length: int
    ) -> Iterable[int]: ...

    def write(self, data: bytes) -> int: ...

    def read(self, max_length: int, timeout_ms: int = 0) -> Iterable[int]: ...

    def close(self) -> None: ...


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
        return f"path:{self.path.hex()}"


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
        if not selector.startswith("path:"):
            raise ValueError("--device must use a path:<hex> HID selector")
        try:
            wanted = bytes.fromhex(selector.removeprefix("path:"))
        except ValueError as exc:
            raise ValueError("--device must use a path:<hex> HID selector") from exc
        matches = [candidate for candidate in candidates if candidate.path == wanted]
        if len(matches) == 1:
            return matches[0]
        raise ValueError("selected OHBP HID interface was not found")
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise ValueError("no OHBP HID interfaces were found")
    selectors = ", ".join(candidate.selector for candidate in candidates)
    raise ValueError(
        f"multiple OHBP adapters found; select one with --device ({selectors})"
    )


def read_feature_report(device: HidDevice, report_id: int) -> bytes:
    try:
        raw = bytes(device.get_feature_report(report_id, _REPORT_SIZE))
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
