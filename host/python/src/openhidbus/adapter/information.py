"""Validated adapter identity and channel information snapshots."""

from dataclasses import dataclass

from openhidbus.codecs import DeviceIdentity
from openhidbus.i2c import I2cInfo
from openhidbus.spi import SpiInfo
from openhidbus.transport.backend import InvalidFeatureReportError
from openhidbus.transport.session import HidSession


@dataclass(frozen=True)
class AdapterStatus:
    """One decoded snapshot of Device Identity and available bus INFO."""

    identity: DeviceIdentity
    i2c_infos: dict[int, I2cInfo]
    spi_infos: dict[int, SpiInfo]
    unavailable_i2c: tuple[int, ...]
    unavailable_spi: tuple[int, ...]


class AdapterInformation:
    """Read and retain information from one existing HID session."""

    def __init__(self, session: HidSession) -> None:
        self._session = session
        self.identity = session.identity
        self._i2c_infos: dict[int, I2cInfo] = {}
        self._spi_infos: dict[int, SpiInfo] = {}
        self._unavailable_i2c: set[int] = set()
        self._unavailable_spi: set[int] = set()
        self.refresh()

    @property
    def status(self) -> AdapterStatus:
        return AdapterStatus(
            self.identity,
            dict(self._i2c_infos),
            dict(self._spi_infos),
            tuple(sorted(self._unavailable_i2c)),
            tuple(sorted(self._unavailable_spi)),
        )

    def i2c_info(self, channel: int) -> I2cInfo:
        if (
            not isinstance(channel, int)
            or isinstance(channel, bool)
            or channel < 0
        ):
            raise ValueError("invalid I2C channel")
        try:
            return self._i2c_infos[channel]
        except KeyError as exc:
            raise ValueError("I2C channel has no valid INFO snapshot") from exc

    def spi_info(self, channel: int) -> SpiInfo:
        if (
            not isinstance(channel, int)
            or isinstance(channel, bool)
            or channel < 0
        ):
            raise ValueError("invalid SPI channel")
        try:
            return self._spi_infos[channel]
        except KeyError as exc:
            raise ValueError("SPI channel has no valid INFO snapshot") from exc

    def refresh(self) -> AdapterStatus:
        """Read every advertised channel INFO into a facade view."""
        i2c_infos: dict[int, I2cInfo] = {}
        spi_infos: dict[int, SpiInfo] = {}
        unavailable_i2c: set[int] = set()
        unavailable_spi: set[int] = set()

        for channel in range(self.identity.i2c_count):
            try:
                report = self.feature_report(0x20 + 2 * channel)
                i2c_infos[channel] = I2cInfo.from_report(self.identity, channel, report)
            except (InvalidFeatureReportError, ValueError):
                unavailable_i2c.add(channel)

        for channel in range(self.identity.spi_count):
            try:
                report = self.feature_report(0x40 + 2 * channel)
                spi_infos[channel] = SpiInfo.from_report(self.identity, channel, report)
            except (InvalidFeatureReportError, ValueError):
                unavailable_spi.add(channel)

        self._i2c_infos = i2c_infos
        self._spi_infos = spi_infos
        self._unavailable_i2c = unavailable_i2c
        self._unavailable_spi = unavailable_spi
        return self.status

    def feature_report(self, report_id: int) -> bytes:
        report = self._session.feature_report(report_id)
        if report_id in (0x20 + 2 * channel for channel in range(self.identity.i2c_count)):
            channel = (report_id - 0x20) // 2
            try:
                self._i2c_infos[channel] = I2cInfo.from_report(
                    self.identity, channel, report
                )
                self._unavailable_i2c.discard(channel)
            except ValueError:
                self._i2c_infos.pop(channel, None)
                self._unavailable_i2c.add(channel)
        if report_id in (0x40 + 2 * channel for channel in range(self.identity.spi_count)):
            channel = (report_id - 0x40) // 2
            try:
                self._spi_infos[channel] = SpiInfo.from_report(
                    self.identity, channel, report
                )
                self._unavailable_spi.discard(channel)
            except ValueError:
                self._spi_infos.pop(channel, None)
                self._unavailable_spi.add(channel)
        return report
