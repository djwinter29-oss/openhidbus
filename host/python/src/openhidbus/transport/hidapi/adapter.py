"""Opened read-only HIDAPI adapter and its lifetime."""

from importlib import import_module
from typing import NoReturn, cast

from ...errors import (
    OpenHidBusError,
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
    _cleanup_preserving_error,
)
from ...i2c.info import I2cInfo
from ...protocol.identity import DeviceIdentity
from ...spi.info import SpiInfo
from .backend import HidDevice, HidModule, enumerate_candidates, select_candidate
from .discovery import discover

_BUS_IO_LIMITATION = (
    "HIDAPI discovery is read-only: this backend cannot establish exclusive "
    "interface ownership or exclude stale traffic required before bus I/O"
)


def _close_device(device: HidDevice) -> None:
    try:
        device.close()
    except OSError as exc:
        raise TransportError("failed to close HID interface") from exc


class HidAdapter:
    """Opened interface with validated, read-only discovery results."""

    def __init__(
        self,
        device: HidDevice,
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
        _close_device(self._device)


def open_adapter(selector: str | None = None) -> HidAdapter:
    """Open one OHBP HID interface and read its validated identity and INFO."""
    try:
        hid_module = cast(HidModule, import_module("hid"))
    except ImportError as exc:
        raise UnsupportedOperationError(
            "HID access requires the optional hidapi dependency; "
            "install openhidbus[hid]"
        ) from exc

    candidate = select_candidate(enumerate_candidates(hid_module), selector)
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
    return HidAdapter(device, identity, i2c_infos, spi_infos, candidate.path)
