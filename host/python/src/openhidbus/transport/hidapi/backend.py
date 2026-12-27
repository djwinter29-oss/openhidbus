"""HIDAPI device selection and Feature report access."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import os
from typing import Protocol

from ...errors import TransportError
from ...protocol.hid import normalize_report

_USAGE_PAGE = 0xFF4F
_USAGE = 0x4842
_REPORT_SIZE = 64


class InvalidFeatureReportError(TransportError):
    """A Feature report has an invalid canonical length or ID."""


class HidDevice(Protocol):
    def open_path(self, path: bytes) -> None: ...

    def get_feature_report(
        self, report_num: int, max_length: int
    ) -> Iterable[int]: ...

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


def enumerate_candidates(hid_module: HidModule) -> list[Candidate]:
    candidates = []
    try:
        entries = hid_module.enumerate(0, 0)
    except OSError as exc:
        raise TransportError("failed to enumerate HID interfaces") from exc
    for entry in entries:
        if entry.get("usage_page") != _USAGE_PAGE or entry.get("usage") != _USAGE:
            continue
        path = _candidate_path(entry.get("path"))
        if path is not None:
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
