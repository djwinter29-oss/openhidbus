"""Opened HIDAPI adapter and its lifetime."""

from importlib import import_module
import os
import sys
import time
from collections.abc import Iterable
from typing import cast

from ...errors import (
    OpenHidBusError,
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
    _cleanup_preserving_error,
)
from ...i2c.channel import I2cChannel
from ...i2c.info import I2cInfo
from ...protocol.identity import DeviceIdentity
from ...spi.channel import SpiChannel
from ...spi.info import SpiInfo
from .backend import (
    HidDevice,
    HidModule,
    Candidate,
    enumerate_candidates,
    read_feature_report,
    select_candidate,
)
from .channels import HidChannels
from .discovery import discover

_BUS_IO_LIMITATION = (
    "HIDAPI discovery is read-only; reopen with reset_usb_on_start=True "
    "to establish a fresh bus session"
)


def _close_device(device: HidDevice) -> None:
    try:
        device.close()
    except OSError as exc:
        raise TransportError("failed to close HID interface") from exc


class HidAdapter:
    """Opened HID interface with validated identity and channel snapshots."""

    def __init__(
        self,
        device: HidDevice,
        identity: DeviceIdentity,
        i2c_infos: dict[int, I2cInfo],
        spi_infos: dict[int, SpiInfo],
        path: bytes,
        *,
        bus_io: bool = False,
        expected_spi_cs_high: int = 0,
        ownership_fd: int | None = None,
    ) -> None:
        self._device = device
        self.identity = identity
        self._i2c_infos = dict(i2c_infos)
        self._spi_infos = dict(spi_infos)
        self._path = path
        self._closed = False
        self._session_failed = False
        self._ownership_fd = ownership_fd
        self._channels = (
            HidChannels(self, i2c_infos, spi_infos, expected_spi_cs_high)
            if bus_io
            else None
        )

    def __enter__(self) -> "HidAdapter":
        if self._closed:
            raise ValueError("adapter is closed")
        return self

    def __exit__(
        self, exc_type: object, exc: BaseException | None, traceback: object
    ) -> None:
        _cleanup_preserving_error(self.close, exc)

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

    def i2c_channel(self, channel: int) -> I2cChannel:
        info = self.i2c_info(channel)
        if self._channels is None:
            raise UnsupportedOperationError(_BUS_IO_LIMITATION)
        if info.state not in (0, 3):
            raise UnsupportedOperationError("I2C channel is inhibited or resetting")
        return self._channels.i2c_channel(channel)

    def spi_channel(self, channel: int) -> SpiChannel:
        info = self.spi_info(channel)
        if self._channels is None:
            raise UnsupportedOperationError(_BUS_IO_LIMITATION)
        if info.state not in (0, 3):
            raise UnsupportedOperationError("SPI channel is inhibited or resetting")
        return self._channels.spi_channel(channel)

    def _write_report(self, report: bytes) -> int:
        if self._closed:
            raise OSError("HID interface is closed")
        if len(report) != 64 or report[0] not in self._data_report_ids():
            raise ValueError("invalid HID Output report")
        return self._device.write(report)

    def _read_report(self, size: int, timeout_ms: int) -> Iterable[int]:
        if self._closed:
            raise OSError("HID interface is closed")
        return self._device.read(size, timeout_ms)

    def _read_i2c_or_spi_info(
        self, family: str, channel: int
    ) -> I2cInfo | SpiInfo:
        if family == "i2c":
            report_id = 0x20 + 2 * channel
            i2c_info = I2cInfo.from_report(
                self.identity, channel, self._read_feature(report_id)
            )
            self._i2c_infos[channel] = i2c_info
            return i2c_info
        if family == "spi":
            report_id = 0x40 + 2 * channel
            spi_info = SpiInfo.from_report(
                self.identity, channel, self._read_feature(report_id)
            )
            self._spi_infos[channel] = spi_info
            return spi_info
        raise ValueError("invalid channel family")

    def _read_feature(self, report_id: int) -> bytes:
        return read_feature_report(self._device, report_id)

    def _data_report_ids(self) -> frozenset[int]:
        return frozenset(
            [data_id for _, data_id in self.identity.i2c_report_ids()]
            + [data_id for _, data_id in self.identity.spi_report_ids()]
        )

    @staticmethod
    def _boottime() -> float:
        clock = getattr(time, "CLOCK_BOOTTIME", None)
        if clock is None:
            return time.monotonic()
        return time.clock_gettime(clock)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            _close_device(self._device)
        except Exception as exc:
            _cleanup_preserving_error(self._release_ownership_lock, exc)
            raise
        self._release_ownership_lock()

    def _release_ownership_lock(self) -> None:
        if self._ownership_fd is None:
            return
        descriptor = self._ownership_fd
        self._ownership_fd = None
        try:
            os.close(descriptor)
        except OSError as exc:
            raise TransportError("failed to release adapter ownership lock") from exc

    def _take_ownership_lock(self, descriptor: int) -> None:
        if self._ownership_fd is not None:
            raise ValueError("adapter already owns an ownership lock")
        self._ownership_fd = descriptor


def open_adapter(
    selector: str | None = None,
    *,
    reset_usb_on_start: bool = False,
    spi_cs_polarity_mask: int = 0,
) -> HidAdapter:
    """Open read-only, or explicitly reset and open a live Linux bus session."""
    if not isinstance(reset_usb_on_start, bool):
        raise ValueError("reset_usb_on_start must be a boolean")
    if (
        not isinstance(spi_cs_polarity_mask, int)
        or isinstance(spi_cs_polarity_mask, bool)
        or not 0 <= spi_cs_polarity_mask <= 0xFF
    ):
        raise ValueError("SPI chip-select polarity mask must be between 0 and 0xff")
    try:
        hid_module = cast(HidModule, import_module("hid"))
    except ImportError as exc:
        raise UnsupportedOperationError(
            "HID access requires the optional hidapi dependency; "
            "install openhidbus[hid]"
        ) from exc

    candidate = select_candidate(enumerate_candidates(hid_module), selector)
    if reset_usb_on_start:
        if sys.platform != "linux":
            raise UnsupportedOperationError(
                "explicit USB-reset bus access is supported only on Linux"
            )
        from .linux import open_direct_adapter

        return open_direct_adapter(
            hid_module, candidate, spi_cs_polarity_mask
        )
    return _open_candidate(hid_module, candidate)


def _open_candidate(
    hid_module: HidModule,
    candidate: Candidate,
    *,
    bus_io: bool = False,
    expected_spi_cs_high: int = 0,
) -> HidAdapter:
    try:
        device = hid_module.device()
    except OSError as exc:
        raise TransportError("failed to create HID device") from exc
    try:
        try:
            device.open_path(candidate.path)
        except OSError as exc:
            raise TransportError("failed to open HID interface") from exc
        identity, i2c_infos, spi_infos = discover(device)
        if not i2c_infos and not spi_infos:
            raise OpenHidBusError("adapter advertises no channel with valid INFO")
    except SessionMismatchError:
        error = OpenHidBusError(
            "adapter session changed during discovery; rerun the command"
        )
        _cleanup_preserving_error(lambda: _close_device(device), error)
        raise error from None
    except BaseException as exc:
        _cleanup_preserving_error(lambda: _close_device(device), exc)
        raise
    try:
        return HidAdapter(
            device,
            identity,
            i2c_infos,
            spi_infos,
            candidate.path,
            bus_io=bus_io,
            expected_spi_cs_high=expected_spi_cs_high,
        )
    except BaseException as exc:
        _cleanup_preserving_error(lambda: _close_device(device), exc)
        raise
