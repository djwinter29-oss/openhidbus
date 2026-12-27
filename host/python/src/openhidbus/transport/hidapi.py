"""Read-only HIDAPI discovery for OHBP adapters."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from importlib import import_module
import logging
import os
from typing import NoReturn, Protocol, cast

from ..errors import (
    OpenHidBusError,
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
)
from ..i2c.info import I2cInfo
from ..protocol.hid import normalize_report
from ..protocol.identity import DeviceIdentity
from ..spi.info import SpiInfo

_USAGE_PAGE = 0xFF4F
_USAGE = 0x4842
_REPORT_SIZE = 64
_logger = logging.getLogger(__name__)

_BUS_IO_LIMITATION = (
    "HIDAPI discovery is read-only: this backend cannot establish exclusive "
    "interface ownership or exclude stale traffic required before bus I/O"
)


class _InvalidFeatureReportError(TransportError):
    pass


class _HidDevice(Protocol):
    def open_path(self, path: bytes) -> None: ...

    def get_feature_report(
        self, report_num: int, max_length: int
    ) -> Iterable[int]: ...

    def close(self) -> None: ...


class _HidModule(Protocol):
    def enumerate(
        self, vendor_id: int = 0, product_id: int = 0
    ) -> list[Mapping[str, object]]: ...

    def device(self) -> _HidDevice: ...


@dataclass(frozen=True)
class _Candidate:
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


def _enumerate(hid_module: _HidModule) -> list[_Candidate]:
    candidates = []
    for entry in hid_module.enumerate(0, 0):
        if entry.get("usage_page") != _USAGE_PAGE or entry.get("usage") != _USAGE:
            continue
        path = _candidate_path(entry.get("path"))
        if path is not None:
            candidates.append(_Candidate(path))
    return candidates


def _select_candidate(
    candidates: list[_Candidate], selector: str | None
) -> _Candidate:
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


def _feature_report(device: _HidDevice, report_id: int) -> bytes:
    try:
        raw = bytes(device.get_feature_report(report_id, _REPORT_SIZE))
    except OSError as exc:
        raise TransportError(
            f"failed to read HID Feature report 0x{report_id:02x}"
        ) from exc
    try:
        return normalize_report(raw, report_id)
    except TransportError as exc:
        raise _InvalidFeatureReportError(
            f"invalid HID Feature report 0x{report_id:02x}"
        ) from exc


def _discover(
    device: _HidDevice,
) -> tuple[DeviceIdentity, dict[int, I2cInfo], dict[int, SpiInfo]]:
    identity = DeviceIdentity.from_report(_feature_report(device, 0x01))
    i2c_infos: dict[int, I2cInfo] = {}
    spi_infos: dict[int, SpiInfo] = {}

    for channel in range(identity.i2c_count):
        report_id = 0x20 + 2 * channel
        try:
            i2c_infos[channel] = I2cInfo.from_report(
                identity, channel, _feature_report(device, report_id)
            )
        except SessionMismatchError:
            raise
        except (ValueError, _InvalidFeatureReportError) as exc:
            _logger.warning("Skipping invalid I2C INFO report 0x%02x: %s", report_id, exc)
            continue

    for channel in range(identity.spi_count):
        report_id = 0x40 + 2 * channel
        try:
            spi_infos[channel] = SpiInfo.from_report(
                identity, channel, _feature_report(device, report_id)
            )
        except SessionMismatchError:
            raise
        except (ValueError, _InvalidFeatureReportError) as exc:
            _logger.warning("Skipping invalid SPI INFO report 0x%02x: %s", report_id, exc)
            continue

    report = _feature_report(device, 0x02)
    if report[1] == 1 and not any(report[2:]):
        raise OpenHidBusError(
            "adapter is rebooting; wait for it to return before using it"
        )
    if report[1] != 0 or any(report[2:]):
        raise TransportError("invalid System Reset Feature report")
    return identity, i2c_infos, spi_infos


class HidAdapter:
    """Opened interface with validated, read-only discovery results."""

    def __init__(
        self,
        device: _HidDevice,
        identity: DeviceIdentity,
        i2c_infos: dict[int, I2cInfo],
        spi_infos: dict[int, SpiInfo],
        path: bytes,
    ) -> None:
        self._device = device
        self.identity = identity
        self._i2c_infos = dict(i2c_infos)
        self._spi_infos = dict(spi_infos)
        self._path = path
        self._closed = False

    def __enter__(self) -> "HidAdapter":
        if self._closed:
            raise ValueError("adapter is closed")
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    @property
    def selector(self) -> str:
        return f"path:{self._path.hex()}"

    def i2c_info(self, channel: int) -> I2cInfo:
        """Return the validated I²C INFO snapshot from discovery."""
        if not isinstance(channel, int) or isinstance(channel, bool) or channel < 0:
            raise ValueError("invalid I2C channel")
        try:
            return self._i2c_infos[channel]
        except KeyError as exc:
            raise ValueError(
                "I2C channel is not advertised or has invalid INFO"
            ) from exc

    def spi_info(self, channel: int) -> SpiInfo:
        """Return the validated SPI INFO snapshot from discovery."""
        if not isinstance(channel, int) or isinstance(channel, bool) or channel < 0:
            raise ValueError("invalid SPI channel")
        try:
            return self._spi_infos[channel]
        except KeyError as exc:
            raise ValueError(
                "SPI channel is not advertised or has invalid INFO"
            ) from exc

    def i2c_channel(self, channel: int) -> NoReturn:
        self.i2c_info(channel)
        raise UnsupportedOperationError(_BUS_IO_LIMITATION)

    def spi_channel(self, channel: int) -> NoReturn:
        self.spi_info(channel)
        raise UnsupportedOperationError(_BUS_IO_LIMITATION)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._device.close()
        except OSError as exc:
            raise TransportError("failed to close HID interface") from exc


def open_adapter(selector: str | None = None) -> HidAdapter:
    """Open one OHBP HID interface and read its validated identity and INFO."""
    try:
        hid_module = cast(_HidModule, import_module("hid"))
    except ImportError as exc:
        raise UnsupportedOperationError(
            "HID access requires the optional hidapi dependency; "
            "install openhidbus[hid]"
        ) from exc

    candidate = _select_candidate(_enumerate(hid_module), selector)
    device = hid_module.device()
    try:
        device.open_path(candidate.path)
        identity, i2c_infos, spi_infos = _discover(device)
        if not i2c_infos and not spi_infos:
            raise OpenHidBusError("adapter advertises no channel with valid INFO")
    except SessionMismatchError:
        device.close()
        raise OpenHidBusError(
            "adapter session changed during discovery; rerun the command"
        ) from None
    except Exception:
        device.close()
        raise
    return HidAdapter(device, identity, i2c_infos, spi_infos, candidate.path)
