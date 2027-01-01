# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2027 Ji Dong

"""The OHBP operation surface of an already-opened adapter."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

from openhidbus.errors import NotFoundError, SessionMismatchError, _cleanup_preserving_error
from openhidbus.ohbp.i2c_info import I2cInfo
from openhidbus.ohbp.reports import DeviceIdentity, SystemStatus, validate_system_reset
from openhidbus.ohbp.spi_info import SpiInfo

if TYPE_CHECKING:
    from openhidbus._channels import HidChannel
    from openhidbus.ohbp.i2c_host_channel import HidI2cChannel
    from openhidbus.ohbp.spi_channel import SpiChannel, SpiExternalSelectCoordinator


class AdapterHandle(ABC):
    """Opened adapter protocol handle; discovery belongs to ``open_adapter()``.

    Wire decoding and report mapping live here. Typed reads describe adapter
    and channel Feature reports; raw operations retain canonical bytes.
    The opened implementation supplies shared I/O, session invalidation and
    connection lifetime. Reset authorization belongs to adapter control.
    """

    def __init__(
        self,
        identity: DeviceIdentity,
    ) -> None:
        if (
            not isinstance(identity, DeviceIdentity)
            or any(
                type(count) is not int or not 0 <= count <= 16
                for count in (identity.i2c_count, identity.spi_count)
            )
            or not (identity.i2c_count or identity.spi_count)
            or type(identity.session_id) is not int
            or not 1 <= identity.session_id <= 0xFFFF
        ):
            raise ValueError("invalid opened Device Identity")
        self.identity = identity

    def read_identity(self) -> DeviceIdentity:
        """Read identity without silently adopting another session or report layout."""
        report = self.read_adapter_feature()
        try:
            identity = DeviceIdentity.from_report(report)
        except ValueError as decode_error:
            failure = SessionMismatchError("invalid Device Identity; rediscovery is required")
            failure.__cause__ = decode_error
            self._fail_identity(failure)
            raise
        if (
            identity.session_id != self.identity.session_id
            or identity.i2c_count != self.identity.i2c_count
            or identity.spi_count != self.identity.spi_count
        ):
            error = SessionMismatchError("Device Identity changed; rediscovery is required")
            self._fail_identity(error)
            raise error
        return identity

    def read_system_status(self) -> SystemStatus:
        """Decode the current System Reset Feature status without writing."""
        return SystemStatus.from_report(self._read_feature(0x02))

    def read_i2c_info(self, channel: int, *, diagnostic: bool = False) -> I2cInfo:
        """Read and decode current I2C INFO, fencing a mismatched session."""
        report = self.read_i2c_channel_feature(channel, diagnostic=diagnostic)
        try:
            return I2cInfo.from_report(self.identity, channel, report)
        except SessionMismatchError as error:
            self._fail_identity(error)
            raise

    def read_spi_info(self, channel: int, *, diagnostic: bool = False) -> SpiInfo:
        """Read and decode current SPI INFO, fencing a mismatched session."""
        report = self.read_spi_channel_feature(channel, diagnostic=diagnostic)
        try:
            return SpiInfo.from_report(self.identity, channel, report)
        except SessionMismatchError as error:
            self._fail_identity(error)
            raise

    def open_i2c_channel(self, channel: int, *, rate_hz: int | None = None) -> HidI2cChannel:
        """Open an OHBP I2C channel with shared preparation and recovery."""
        from openhidbus.ohbp.i2c_host_channel import open_i2c_channel

        return open_i2c_channel(self, channel, rate_hz=rate_hz)

    def open_spi_channel(
        self,
        channel: int,
        expected_cs_high: int,
        *,
        no_external_selects: bool = False,
        external_select_coordinator: SpiExternalSelectCoordinator | None = None,
    ) -> SpiChannel:
        """Open an OHBP SPI channel with explicit board/select safety inputs."""
        from openhidbus.ohbp.spi_host_channel import open_spi_channel

        return open_spi_channel(
            self,
            channel,
            expected_cs_high,
            no_external_selects=no_external_selects,
            external_select_coordinator=external_select_coordinator,
        )

    def read_adapter_feature(self) -> bytes:
        """Read the fixed adapter Feature report, including its report ID."""
        return self._read_feature(0x01)

    def write_adapter_feature(self, payload: bytes) -> object:
        """Validate System Reset wire bytes; the implementation controls authorization."""
        if not isinstance(payload, bytes) or len(payload) != 63:
            raise ValueError("adapter Feature payload must contain 63 bytes")
        validate_system_reset(payload)
        return self._write_feature(0x02, payload)

    def read_i2c_channel_feature(self, channel: int, *, diagnostic: bool = False) -> bytes:
        """Read an advertised I2C channel's canonical INFO Feature report."""
        return self._read_channel_feature(channel, spi=False, diagnostic=diagnostic)

    def read_spi_channel_feature(self, channel: int, *, diagnostic: bool = False) -> bytes:
        """Read an advertised SPI channel's canonical INFO Feature report."""
        return self._read_channel_feature(channel, spi=True, diagnostic=diagnostic)

    def send_i2c_channel(self, channel: int, command_stream: bytes) -> bytes:
        """Send I2C command bytes and wait for a response; never retry."""
        return self._send_channel(channel, command_stream, spi=False)

    def send_spi_channel(self, channel: int, command_stream: bytes) -> bytes:
        """Send SPI command bytes and wait for a response; never retry."""
        return self._send_channel(channel, command_stream, spi=True)

    def _channel_report_ids(self, channel: int, *, spi: bool) -> tuple[int, int]:
        kind = "SPI" if spi else "I2C"
        if type(channel) is not int or channel < 0:
            raise ValueError(f"invalid {kind} channel")
        count = self.identity.spi_count if spi else self.identity.i2c_count
        if channel >= count:
            raise NotFoundError(f"{kind} channel is not advertised")
        feature_id = (0x40 if spi else 0x20) + 2 * channel
        return feature_id, feature_id + 1

    def _read_channel_feature(self, channel: int, *, spi: bool, diagnostic: bool) -> bytes:
        report_id = self._channel_report_ids(channel, spi=spi)[0]
        if not isinstance(diagnostic, bool):
            raise ValueError("diagnostic must be a boolean")
        return self._read_feature(report_id, diagnostic=diagnostic)

    def _send_channel(self, channel: int, command_stream: bytes, *, spi: bool) -> bytes:
        if not isinstance(command_stream, bytes):
            raise ValueError("command_stream must be bytes")
        report_id = self._channel_report_ids(channel, spi=spi)[1]
        return self._exchange_stream(report_id, command_stream)

    @abstractmethod
    def _read_feature(self, report_id: int, *, diagnostic: bool = False) -> bytes: ...

    @abstractmethod
    def _write_feature(self, report_id: int, payload: bytes) -> object: ...

    def _exchange_stream(self, report_id: int, command_stream: bytes) -> bytes:
        if report_id >= 0x41:
            from openhidbus.ohbp.spi_host_channel import _exchange_spi_stream

            return _exchange_spi_stream(self, (report_id - 0x41) // 2, command_stream)
        from openhidbus.ohbp.i2c_host_channel import _exchange_i2c_stream

        return _exchange_i2c_stream(self, (report_id - 0x21) // 2, command_stream)

    @abstractmethod
    def _channel(self, report_id: int, max_message_size: int, operation_ms: int) -> HidChannel: ...

    @abstractmethod
    def _existing_channel(self, report_id: int) -> HidChannel | None: ...

    @abstractmethod
    def _fail_identity(self, error: SessionMismatchError) -> None: ...

    @abstractmethod
    def close(self, *, native_wait_timeout: float | None = None) -> None: ...

    def __enter__(self) -> AdapterHandle:
        return self

    def __exit__(self, exc_type: object, exc: BaseException | None, traceback: object) -> None:
        _cleanup_preserving_error(self.close, exc)
