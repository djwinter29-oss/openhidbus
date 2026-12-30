# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Validated adapter identity and channel information snapshots."""

from dataclasses import dataclass, replace
from threading import RLock

from openhidbus.backends.hidapi import InvalidFeatureReportError
from openhidbus.codecs import DeviceIdentity, SystemStatus
from openhidbus.errors import SessionMismatchError
from openhidbus.i2c import I2cInfo
from openhidbus.session.connection import HidSession
from openhidbus.spi import SpiInfo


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
        self._cache_lock = RLock()
        self.identity = session.identity
        self._i2c_infos: dict[int, I2cInfo] = {}
        self._spi_infos: dict[int, SpiInfo] = {}
        self._i2c_baselines: dict[int, I2cInfo] = {}
        self._spi_baselines: dict[int, SpiInfo] = {}
        self._unavailable_i2c: set[int] = set()
        self._unavailable_spi: set[int] = set()
        self.refresh()

    @property
    def status(self) -> AdapterStatus:
        with self._cache_lock:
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
        with self._cache_lock:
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
        with self._cache_lock:
            try:
                return self._spi_infos[channel]
            except KeyError as exc:
                raise ValueError("SPI channel has no valid INFO snapshot") from exc

    def refresh(self) -> AdapterStatus:
        """Read every advertised channel INFO into a facade view."""
        for channel in range(self.identity.i2c_count):
            try:
                self.feature_report(0x20 + 2 * channel)
            except (InvalidFeatureReportError, ValueError):
                continue

        for channel in range(self.identity.spi_count):
            try:
                self.feature_report(0x40 + 2 * channel)
            except (InvalidFeatureReportError, ValueError):
                continue

        return self.status

    def read_system_status(self) -> SystemStatus:
        """Read fresh reboot status without issuing a reset or channel command."""
        return SystemStatus.from_report(self._session.feature_report(0x02))

    def feature_report(self, report_id: int) -> bytes:
        with self._session.info_operation(report_id):
            try:
                report = self._session.feature_report(report_id)
            except InvalidFeatureReportError:
                self._record_invalid(report_id)
                self._session.invalidate_info(report_id)
                raise
            unusable = False
            changed = False
            unresolved_reset = False
            with self._cache_lock:
                if report_id in (0x20 + 2 * channel for channel in range(self.identity.i2c_count)):
                    channel = (report_id - 0x20) // 2
                    try:
                        info = I2cInfo.from_report(
                            self.identity, channel, report
                        )
                        previous = self._i2c_baselines.get(channel)
                        if previous is not None and (
                            info.capabilities != previous.capabilities
                            or info.stretch_ms != previous.stretch_ms
                            or info.operation_ms != previous.operation_ms
                        ):
                            raise SessionMismatchError("I2C capabilities changed in the session")
                        cached = self._i2c_infos.get(channel)
                        if cached is not None and cached.state == 0 and info.state == 3:
                            raise SessionMismatchError(
                                "I2C clock state changed; rediscovery is required"
                            )
                        changed = cached is not None and (
                            info.state != cached.state or info.clock_hz != cached.clock_hz
                        )
                        self._i2c_baselines.setdefault(channel, info)
                        self._i2c_infos[channel] = info
                        self._unavailable_i2c.discard(channel)
                        unusable = info.state in (1, 2)
                        unresolved_reset = unusable
                    except SessionMismatchError as exc:
                        self._i2c_infos.pop(channel, None)
                        self._unavailable_i2c.add(channel)
                        self._session.fail_identity(exc)
                        raise
                    except ValueError:
                        self._i2c_infos.pop(channel, None)
                        self._unavailable_i2c.add(channel)
                        unusable = True
                if report_id in (0x40 + 2 * channel for channel in range(self.identity.spi_count)):
                    channel = (report_id - 0x40) // 2
                    try:
                        spi_info = SpiInfo.from_report(
                            self.identity, channel, report
                        )
                        previous_spi = self._spi_baselines.get(channel)
                        if previous_spi is not None and (
                            replace(
                                spi_info.capabilities,
                                cs_high=previous_spi.capabilities.cs_high,
                            ) != previous_spi.capabilities
                            or spi_info.config_features != previous_spi.config_features
                            or spi_info.operation_ms != previous_spi.operation_ms
                        ):
                            raise SessionMismatchError("SPI capabilities changed in the session")
                        cached_spi = self._spi_infos.get(channel)
                        if cached_spi is not None and cached_spi.state == 0 and spi_info.state == 3:
                            raise SessionMismatchError(
                                "SPI clock state changed; rediscovery is required"
                            )
                        changed = cached_spi is not None and (
                            spi_info.state != cached_spi.state
                            or spi_info.clock_hz != cached_spi.clock_hz
                            or spi_info.capabilities.cs_high != cached_spi.capabilities.cs_high
                            or spi_info.settings != cached_spi.settings
                            or spi_info.word_delay_us != cached_spi.word_delay_us
                            or spi_info.post_transfer_delay_us != cached_spi.post_transfer_delay_us
                        )
                        self._spi_baselines.setdefault(channel, spi_info)
                        self._spi_infos[channel] = spi_info
                        self._unavailable_spi.discard(channel)
                        unusable = spi_info.state in (1, 2)
                        unresolved_reset = unusable
                    except SessionMismatchError as exc:
                        self._spi_infos.pop(channel, None)
                        self._unavailable_spi.add(channel)
                        self._session.fail_identity(exc)
                        raise
                    except ValueError:
                        self._spi_infos.pop(channel, None)
                        self._unavailable_spi.add(channel)
                        unusable = True
            if unusable:
                self._session.invalidate_info(report_id, unresolved_reset=unresolved_reset)
            elif changed:
                self._session.invalidate_info(report_id, if_no_pending=True)
            return report

    def _record_invalid(self, report_id: int) -> None:
        with self._cache_lock:
            if report_id in (0x20 + 2 * channel for channel in range(self.identity.i2c_count)):
                channel = (report_id - 0x20) // 2
                self._i2c_infos.pop(channel, None)
                self._unavailable_i2c.add(channel)
            elif report_id in (0x40 + 2 * channel for channel in range(self.identity.spi_count)):
                channel = (report_id - 0x40) // 2
                self._spi_infos.pop(channel, None)
                self._unavailable_spi.add(channel)
