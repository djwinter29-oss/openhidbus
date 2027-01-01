# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2027 Ji Dong

"""The OHBP operation surface of an already-opened adapter."""

from __future__ import annotations

from abc import ABC, abstractmethod
from threading import Lock
from typing import TYPE_CHECKING

from openhidbus.errors import (
    NotFoundError,
    SessionMismatchError,
    UnsupportedOperationError,
    _cleanup_preserving_error,
)
from openhidbus.ohbp.i2c_address import I2cAddress
from openhidbus.ohbp.i2c_info import I2cInfo
from openhidbus.ohbp.reports import DeviceIdentity, SystemStatus, validate_system_reset
from openhidbus.ohbp.spi_info import SpiInfo

if TYPE_CHECKING:
    from concurrent.futures import Future

    from openhidbus._channels import ChannelResetAuthorization, ChannelResetResult, HidChannel
    from openhidbus.ohbp.i2c_channel import I2cClockResult
    from openhidbus.ohbp.i2c_commands import I2cTransferResult
    from openhidbus.ohbp.i2c_host_channel import HidI2cChannel
    from openhidbus.ohbp.reset import SystemResetAuthorization, SystemResetOutcome
    from openhidbus.ohbp.spi_channel import (
        SpiClockResult,
        SpiConfigResult,
        SpiExchangeResult,
        SpiExternalSelectCoordinator,
        SpiSettings,
    )
    from openhidbus.ohbp.spi_host_channel import HidSpiChannel


class AdapterHandle(ABC):
    """One opened adapter with decoded information and I2C/SPI operations.

    Private channel engines are retained for this handle's lifetime. They share
    backend correlation, preparation and recovery rather than reopening per call.
    The opened implementation owns I/O and adapter-wide reset authorization.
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
        self._i2c_engines: list[HidI2cChannel | None] = [None] * identity.i2c_count
        self._spi_engines: list[HidSpiChannel | None] = [None] * identity.spi_count
        self._i2c_engine_locks = tuple(Lock() for _ in range(identity.i2c_count))
        self._spi_engine_locks = tuple(Lock() for _ in range(identity.spi_count))
        self._protocol_closed = False

    def get_device_info(self) -> DeviceIdentity:
        """Read identity without silently adopting another session or report layout."""
        report = self._read_adapter_feature()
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

    def _read_system_status(self) -> SystemStatus:
        """Decode the current System Reset Feature status without writing."""
        return SystemStatus.from_report(self._read_feature(0x02))

    def get_i2c_info(self, channel: int, *, diagnostic: bool = False) -> I2cInfo:
        """Read and decode current I2C INFO, fencing a mismatched session."""
        report = self._read_i2c_channel_feature(channel, diagnostic=diagnostic)
        try:
            return I2cInfo.from_report(self.identity, channel, report)
        except SessionMismatchError as error:
            self._fail_identity(error)
            raise

    def get_spi_info(self, channel: int, *, diagnostic: bool = False) -> SpiInfo:
        """Read and decode current SPI INFO, fencing a mismatched session."""
        report = self._read_spi_channel_feature(channel, diagnostic=diagnostic)
        try:
            return SpiInfo.from_report(self.identity, channel, report)
        except SessionMismatchError as error:
            self._fail_identity(error)
            raise

    def _i2c_channel(self, channel: int) -> HidI2cChannel:
        from openhidbus.ohbp.i2c_host_channel import open_i2c_channel

        self._channel_report_ids(channel, spi=False)
        with self._i2c_engine_locks[channel]:
            if self._protocol_closed:
                raise ValueError("adapter is closed")
            engine = self._i2c_engines[channel]
            if engine is None:
                engine = open_i2c_channel(self, channel)
                if self._protocol_closed:
                    error = ValueError("adapter is closed")
                    _cleanup_preserving_error(engine.close, error)
                    raise error
                self._i2c_engines[channel] = engine
            return engine

    def spi_setup(
        self,
        channel: int,
        expected_cs_high: int,
        *,
        no_external_selects: bool = False,
        external_select_coordinator: SpiExternalSelectCoordinator | None = None,
    ) -> None:
        """Bind immutable board/select safety before operating an SPI channel."""
        from openhidbus.ohbp.spi_host_channel import HidSpiChannel

        self._channel_report_ids(channel, spi=True)
        if type(expected_cs_high) is not int or not 0 <= expected_cs_high <= 0xFF:
            raise ValueError("invalid expected SPI polarity mask")
        if no_external_selects is not True and external_select_coordinator is None:
            raise UnsupportedOperationError(
                "SPI requires a no-external-selects declaration or a coordinator"
            )
        with self._spi_engine_locks[channel]:
            if self._protocol_closed:
                raise ValueError("adapter is closed")
            engine = self._spi_engines[channel]
            if engine is not None:
                if expected_cs_high >= 1 << engine.capabilities.cs_count:
                    raise ValueError("invalid expected SPI polarity mask")
                if (
                    engine.board_polarity_mask != expected_cs_high
                    or external_select_coordinator is not None
                    and engine._external_select_coordinator is not external_select_coordinator
                ):
                    raise UnsupportedOperationError("SPI board/select safety is already bound")
                return
            engine = HidSpiChannel(
                self,
                self.get_spi_info(channel),
                expected_cs_high,
                no_external_selects=no_external_selects,
                external_select_coordinator=external_select_coordinator,
            )
            if self._protocol_closed:
                error = ValueError("adapter is closed")
                _cleanup_preserving_error(engine.close, error)
                raise error
            self._spi_engines[channel] = engine

    def _spi_channel(self, channel: int) -> HidSpiChannel:
        self._channel_report_ids(channel, spi=True)
        with self._spi_engine_locks[channel]:
            if self._protocol_closed:
                raise ValueError("adapter is closed")
            engine = self._spi_engines[channel]
            if engine is None:
                raise UnsupportedOperationError("SPI board/select safety requires spi_setup()")
            return engine

    def i2c_transfer(
        self,
        channel: int,
        address: int | I2cAddress,
        write: bytes,
        read_length: int,
        *,
        rate_hz: int | None = None,
    ) -> I2cTransferResult:
        """Perform one transaction, retaining successful counts and received bytes."""
        return self._i2c_channel(channel).transfer_result(
            address, write, read_length, rate_hz=rate_hz
        )

    def i2c_read(
        self,
        channel: int,
        address: int | I2cAddress,
        length: int,
        *,
        rate_hz: int | None = None,
    ) -> bytes:
        return self.i2c_transfer(channel, address, b"", length, rate_hz=rate_hz).read_data

    def i2c_write(
        self,
        channel: int,
        address: int | I2cAddress,
        data: bytes,
        *,
        rate_hz: int | None = None,
    ) -> int:
        return self.i2c_transfer(channel, address, data, 0, rate_hz=rate_hz).write_count

    def i2c_write_read(
        self,
        channel: int,
        address: int | I2cAddress,
        data: bytes,
        length: int,
        *,
        rate_hz: int | None = None,
    ) -> bytes:
        """Write then read with a repeated START, never two separate transactions."""
        if not data or not length:
            raise ValueError("write-read requires both write data and a read length")
        return self.i2c_transfer(channel, address, data, length, rate_hz=rate_hz).read_data

    def i2c_transfer_counted(
        self,
        channel: int,
        address: int | I2cAddress,
        data: bytes,
        max_read_count: int,
        *,
        rate_hz: int | None = None,
    ) -> I2cTransferResult:
        return self._i2c_channel(channel).transfer_counted(
            address, data, max_read_count, rate_hz=rate_hz
        )

    def i2c_probe(
        self,
        channel: int,
        address: int | I2cAddress,
        *,
        read_direction: bool = False,
        rate_hz: int | None = None,
    ) -> I2cTransferResult:
        """Explicit address-only probe; read-direction probes can leave the bus stuck."""
        if not isinstance(read_direction, bool):
            raise ValueError("read_direction must be a boolean")
        engine = self._i2c_channel(channel)
        probe = engine.probe_read if read_direction else engine.probe_write
        return probe(address, rate_hz=rate_hz)

    def i2c_set_clock(self, channel: int, rate_hz: int) -> I2cClockResult:
        return self._i2c_channel(channel).set_clock(rate_hz)

    def i2c_reset(
        self, channel: int, authorization: ChannelResetAuthorization
    ) -> ChannelResetResult:
        return self._i2c_channel(channel).reset(authorization)

    def spi_transfer(
        self,
        channel: int,
        chip_select: int,
        data: bytes,
        read_length: int,
        *,
        mode: int = 0,
        lsb_first: bool = False,
        speed_hz: int | None = None,
        half_duplex: bool = False,
        fill: int = 0,
        settings: SpiSettings | None = None,
    ) -> SpiExchangeResult:
        """One full-duplex exchange, or one explicit half-duplex write-then-read."""
        engine = self._spi_channel(channel)
        if type(chip_select) is not int or not 0 <= chip_select < engine.capabilities.cs_count:
            raise ValueError("invalid SPI chip select")
        return engine.exchange(
            chip_select,
            mode,
            lsb_first,
            bool(engine.board_polarity_mask & (1 << chip_select)),
            speed_hz,
            data,
            read_length,
            half_duplex=half_duplex,
            fill=fill,
            settings=settings,
        )

    def spi_read(
        self,
        channel: int,
        chip_select: int,
        length: int,
        *,
        mode: int = 0,
        lsb_first: bool = False,
        speed_hz: int | None = None,
        fill: int = 0,
    ) -> bytes:
        return self.spi_transfer(
            channel,
            chip_select,
            b"",
            length,
            mode=mode,
            lsb_first=lsb_first,
            speed_hz=speed_hz,
            fill=fill,
        ).data

    def spi_write(
        self,
        channel: int,
        chip_select: int,
        data: bytes,
        *,
        mode: int = 0,
        lsb_first: bool = False,
        speed_hz: int | None = None,
    ) -> None:
        self.spi_transfer(
            channel, chip_select, data, 0, mode=mode, lsb_first=lsb_first, speed_hz=speed_hz
        )

    def spi_set_clock(self, channel: int, ceiling_hz: int) -> SpiClockResult:
        return self._spi_channel(channel).set_clock(ceiling_hz)

    def spi_set_config(self, channel: int, settings: SpiSettings) -> SpiConfigResult:
        return self._spi_channel(channel).set_config(settings)

    def spi_reset(
        self, channel: int, authorization: ChannelResetAuthorization
    ) -> ChannelResetResult:
        return self._spi_channel(channel).reset(authorization)

    def get_spi_cleanup(self, channel: int) -> Future[None] | None:
        """Observe outstanding external-select cleanup, including after adapter close."""
        self._channel_report_ids(channel, spi=True)
        engine = self._spi_engines[channel]
        if engine is None:
            raise UnsupportedOperationError("SPI board/select safety requires spi_setup()")
        return engine.external_select_cleanup

    def device_reset(self, authorization: SystemResetAuthorization) -> SystemResetOutcome:
        """Submit one authorized adapter reset; acceptance does not confirm restart."""
        return self._reset_device(authorization)

    def _reset_device(self, authorization: SystemResetAuthorization) -> SystemResetOutcome:
        raise UnsupportedOperationError("adapter reset is not supported by this implementation")

    def wait_for_device_reset(
        self, outcome: SystemResetOutcome, timeout: float = 5.0
    ) -> AdapterHandle:
        """Re-identify after accepted reset without repeating its write."""
        raise UnsupportedOperationError("reset recovery is not supported by this implementation")

    def _read_adapter_feature(self) -> bytes:
        """Read the fixed adapter Feature report, including its report ID."""
        return self._read_feature(0x01)

    def _write_adapter_feature(self, payload: bytes) -> object:
        """Validate System Reset wire bytes; the implementation controls authorization."""
        if not isinstance(payload, bytes) or len(payload) != 63:
            raise ValueError("adapter Feature payload must contain 63 bytes")
        validate_system_reset(payload)
        return self._write_feature(0x02, payload)

    def _read_i2c_channel_feature(self, channel: int, *, diagnostic: bool = False) -> bytes:
        """Read an advertised I2C channel's canonical INFO Feature report."""
        return self._read_channel_feature(channel, spi=False, diagnostic=diagnostic)

    def _read_spi_channel_feature(self, channel: int, *, diagnostic: bool = False) -> bytes:
        """Read an advertised SPI channel's canonical INFO Feature report."""
        return self._read_channel_feature(channel, spi=True, diagnostic=diagnostic)

    def _send_i2c_channel(self, channel: int, command_stream: bytes) -> bytes:
        """Send I2C command bytes and wait for a response; never retry."""
        return self._send_channel(channel, command_stream, spi=False)

    def _send_spi_channel(self, channel: int, command_stream: bytes) -> bytes:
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
