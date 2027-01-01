# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Adapter Feature-report interpretation and advertised report layout."""

from concurrent.futures import Future
from dataclasses import dataclass
from enum import IntEnum

from openhidbus.errors import OpenHidBusError, TransportError


def _name(raw: bytes) -> str | None:
    name, separator, padding = raw.partition(b"\x00")
    if (separator and any(padding)) or any(not 0x20 <= c <= 0x7E for c in name):
        return None
    return name.decode("ascii") or None


@dataclass(frozen=True)
class DeviceIdentity:
    """Fields from one validated canonical 64-byte Device Identity report."""

    mcu_name: str | None
    board_name: str | None
    firmware_version: tuple[int, int, int] | None
    i2c_count: int
    spi_count: int
    session_id: int

    @classmethod
    def from_report(cls, report: bytes) -> "DeviceIdentity":
        if len(report) != 64 or report[0] != 0x01:
            raise ValueError("invalid Device Identity report length or ID")
        if report[1:5] != b"OHB1":
            raise ValueError("invalid Device Identity signature")
        if report[5] != 1:
            raise ValueError("unsupported OHBP version")
        session_id = int.from_bytes(report[6:8], "little")
        if not session_id:
            raise ValueError("invalid Device Identity session ID")
        i2c_count, spi_count = report[27], report[28]
        if i2c_count > 16 or spi_count > 16 or not (i2c_count or spi_count):
            raise ValueError("invalid channel counts")
        if any(report[29:]):
            raise ValueError("nonzero reserved Device Identity fields")
        version = (report[24], report[25], report[26])
        return cls(
            _name(report[16:24]),
            _name(report[8:16]),
            version if any(version) else None,
            i2c_count,
            spi_count,
            session_id,
        )

    def i2c_report_ids(self) -> tuple[tuple[int, int], ...]:
        """Return INFO and data report ID pairs, in channel order."""
        return tuple((0x20 + 2 * i, 0x21 + 2 * i) for i in range(self.i2c_count))

    def spi_report_ids(self) -> tuple[tuple[int, int], ...]:
        """Return INFO and data report ID pairs, in channel order."""
        return tuple((0x40 + 2 * i, 0x41 + 2 * i) for i in range(self.spi_count))

    def report_declarations(self) -> dict[tuple[int, int], int]:
        """Return the descriptor declarations advertised by this adapter."""
        expected: dict[tuple[int, int], int] = {(11, 1): 4, (11, 2): 7}
        for feature_id, data_id in self.i2c_report_ids():
            expected[(11, feature_id)] = 5
            expected[(9, data_id)] = 2
            expected[(8, data_id)] = 3
        for feature_id, data_id in self.spi_report_ids():
            expected[(11, feature_id)] = 6
            expected[(9, data_id)] = 2
            expected[(8, data_id)] = 3
        return expected


class SystemStatus(IntEnum):
    """Validated read status from the System Reset Feature report."""

    READY = 0
    REBOOTING = 1

    @classmethod
    def from_report(cls, report: bytes) -> "SystemStatus":
        if len(report) != 64 or report[0] != 0x02 or report[1] not in (0, 1) or any(report[2:]):
            raise TransportError("invalid System Reset Feature report")
        return cls(report[1])


@dataclass(frozen=True)
class AdapterStatus:
    """Adapter identity and a fresh System Reset status, without channel INFO."""

    identity: DeviceIdentity
    system_status: SystemStatus


class _AdapterRebootingError(OpenHidBusError):
    """A valid System Reset status reports an ongoing reboot."""


def _validate_reset_ready(report: bytes) -> None:
    if SystemStatus.from_report(report) is SystemStatus.REBOOTING:
        raise _AdapterRebootingError("adapter is rebooting; wait for it to return before using it")


@dataclass(frozen=True)
class SystemResetAuthorization:
    """Evidence required before an adapter-wide System Reset."""

    no_prior_reset_can_arrive: bool
    board_wide_reset_safe: bool


@dataclass(frozen=True)
class SystemResetOutcome:
    """One reset write outcome; acceptance is not restart confirmation."""

    accepted: bool | None
    prior_session_id: int
    selector: str | None = None
    prior_identity: DeviceIdentity | None = None
    error: BaseException | None = None


class SystemResetRecoveryTimeout(TransportError):
    """Restart was not confirmed in time; observe late cleanup through completion."""

    def __init__(self, completion: Future[None]) -> None:
        super().__init__("System Reset restart was not confirmed in time")
        self.completion = completion
