# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
# Copyright (c) 2027 Ji Dong

"""The OHBP operation surface of an already-opened adapter."""

from __future__ import annotations

from dataclasses import dataclass
from threading import Lock
from typing import TYPE_CHECKING

from openhidbus.errors import (
    NotFoundError,
    SessionMismatchError,
    UnsupportedOperationError,
    _cleanup_preserving_error,
)
from openhidbus.ohbp._adapter import (
    SYSTEM_RESET_PAYLOAD,
    DeviceIdentity,
    SystemResetAuthorization,
    SystemResetOutcome,
    SystemStatus,
    validate_system_reset,
)
from openhidbus.ohbp._stream import StreamHeader
from openhidbus.ohbp.i2c_address import I2cAddress
from openhidbus.ohbp.i2c_info import I2cInfo
from openhidbus.ohbp.spi_info import SpiInfo

if TYPE_CHECKING:
    from concurrent.futures import Future

    from openhidbus.ohbp._stream import I2cTransferResult
    from openhidbus.ohbp._transport import (
        ChannelResetAuthorization,
        ChannelResetResult,
        HidChannel,
        HidTransport,
    )
    from openhidbus.ohbp.i2c_channel import HidI2cChannel, I2cClockResult
    from openhidbus.ohbp.spi_channel import (
        HidSpiChannel,
        SpiClockResult,
        SpiConfigResult,
        SpiExchangeResult,
        SpiExternalSelectCoordinator,
        SpiSettings,
    )


@dataclass(frozen=True)
class AdapterStatus:
    """Opened identity and fresh System Reset status, without channel INFO."""

    identity: DeviceIdentity
    system_status: SystemStatus


class Adapter:
    """One opened adapter with decoded information and I2C/SPI operations.

    Channel bindings are retained for this handle's lifetime, without caching
    readiness, clocks or configuration. The transport owns stream correlation.
    This object owns the hardware binding, identity and adapter-wide reset.
    """

    def __init__(
        self,
        transport: HidTransport,
        *,
        auto_bus_io: bool = False,
    ) -> None:
        identity = transport.identity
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
        self._transport = transport
        self.identity = identity
        self._i2c_engines: list[HidI2cChannel | None] = [None] * identity.i2c_count
        self._spi_engines: list[HidSpiChannel | None] = [None] * identity.spi_count
        self._i2c_engine_locks = tuple(Lock() for _ in range(identity.i2c_count))
        self._spi_engine_locks = tuple(Lock() for _ in range(identity.spi_count))
        self._protocol_closed = False
        transport.complete_discovery(auto_bus_io=auto_bus_io)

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
        self.identity = identity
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
        from openhidbus.ohbp.i2c_channel import open_i2c_channel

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
        from openhidbus.ohbp.spi_channel import HidSpiChannel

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

    def send(
        self,
        channel: int,
        cmd: int,
        write: bytes = b"",
        read_length: int = 0,
        *,
        target: int = 0,
        clock_hz: int | None = None,
        fill: int = 0,
        settings: SpiSettings | None = None,
        read_probe: bool = False,
    ) -> bytes:
        """Send one I2C transfer (0x20) or SPI exchange (0x40).

        Sequences are internal. Return reliable read bytes on success; peer
        failures raise DeviceError with status and partial progress. Clock and
        settings are expectations, never implicit configuration. Controls and
        resets use their explicit adapter methods.
        """
        if type(cmd) is not int or cmd not in (0x20, 0x40):
            raise ValueError("send requires I2C_TRANSFER or SPI_EXCHANGE; controls are explicit")
        if not isinstance(write, bytes):
            raise ValueError("write data must be bytes")
        StreamHeader(1, cmd, 0, len(write), read_length, target)
        if not isinstance(read_probe, bool):
            raise ValueError("read probe must be a boolean")
        if type(fill) is not int or not 0 <= fill <= 0xFF:
            raise ValueError("invalid fill byte")
        if target & (0x7C00 if cmd == 0x20 else 0xE000):
            raise ValueError("reserved target bits must be zero")
        if cmd == 0x20:
            if fill or settings is not None:
                raise ValueError("fill and SPI settings do not apply to I2C")
            return self._i2c_channel(channel).send(
                target, write, read_length, rate_hz=clock_hz, read_probe=read_probe
            )
        if read_probe:
            raise ValueError("read-direction probes do not apply to SPI")
        return self._spi_channel(channel).send(
            target, write, read_length, speed_hz=clock_hz, fill=fill, settings=settings
        )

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

    def i2c_setup(self, channel: int) -> None:
        """Bind validated channel limits without configuring the device."""
        self._i2c_channel(channel)

    def i2c_invalidate(self, channel: int) -> None:
        """Fence uncertain channel work without resetting or replaying it."""
        self._i2c_channel(channel).invalidate()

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

    def spi_invalidate(self, channel: int) -> None:
        """Fence uncertain channel work without changing select ownership."""
        self._spi_channel(channel).invalidate()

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
        return self._write_adapter_feature(SYSTEM_RESET_PAYLOAD, authorization=authorization)

    def _read_adapter_feature(self) -> bytes:
        """Read the fixed adapter Feature report, including its report ID."""
        return self._read_feature(0x01)

    def _read_i2c_channel_feature(self, channel: int, *, diagnostic: bool = False) -> bytes:
        """Read an advertised I2C channel's canonical INFO Feature report."""
        return self._read_channel_feature(channel, spi=False, diagnostic=diagnostic)

    def _read_spi_channel_feature(self, channel: int, *, diagnostic: bool = False) -> bytes:
        """Read an advertised SPI channel's canonical INFO Feature report."""
        return self._read_channel_feature(channel, spi=True, diagnostic=diagnostic)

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

    def __exit__(self, exc_type: object, exc: BaseException | None, traceback: object) -> None:
        _cleanup_preserving_error(self.close, exc)

    @property
    def selector(self) -> str:
        return self._transport.selector

    @property
    def name(self) -> str:
        """Reported board/MCU name, falling back to the hardware selector."""
        return self.identity.board_name or self.identity.mcu_name or self.selector

    @property
    def closed(self) -> bool:
        return self._transport.closed

    @property
    def status(self) -> AdapterStatus:
        return AdapterStatus(self.identity, self._read_system_status())

    def __enter__(self) -> Adapter:
        if self._transport.closed:
            raise ValueError("adapter is closed")
        return self

    def _write_adapter_feature(
        self, payload: bytes, *, authorization: SystemResetAuthorization | None = None
    ) -> SystemResetOutcome:
        if not isinstance(payload, bytes) or len(payload) != 63:
            raise ValueError("adapter Feature payload must contain 63 bytes")
        validate_system_reset(payload)
        if not isinstance(authorization, SystemResetAuthorization):
            raise ValueError("validated System Reset authorization is required")
        if not authorization.no_prior_reset_can_arrive:
            raise UnsupportedOperationError(
                "System Reset requires exclusion of every prior reset write"
            )
        if not authorization.board_wide_reset_safe:
            raise UnsupportedOperationError(
                "System Reset requires board-wide physical safety evidence"
            )
        with self._transport._reset_submission():
            identity = self._transport.identity
            try:
                written = self._transport._write_feature_report(b"\x02" + payload)
                if written != 64:
                    raise OSError("short HID Feature write")
            except BaseException as error:
                return SystemResetOutcome(None, identity.session_id, self.selector, identity, error)
            return SystemResetOutcome(True, identity.session_id, self.selector, identity)

    def _write_feature(self, report_id: int, payload: bytes) -> object:
        raise UnsupportedOperationError(
            "raw adapter Feature writes are not admitted; use an authorized adapter operation"
        )

    def _read_feature(self, report_id: int, *, diagnostic: bool = False) -> bytes:
        if diagnostic:
            return self._transport.diagnostic_feature_report(report_id)
        return self._transport.feature_report(report_id)

    def _channel(self, report_id: int, max_message_size: int, operation_ms: int) -> HidChannel:
        return self._transport.channel(report_id, max_message_size, operation_ms)

    def _existing_channel(self, report_id: int) -> HidChannel | None:
        return self._transport.existing_channel(report_id)

    def _fail_identity(self, error: SessionMismatchError) -> None:
        self._transport.fail_identity(error)

    def close(self, *, native_wait_timeout: float | None = None) -> None:
        try:
            if native_wait_timeout is None:
                self._transport.close()
            else:
                self._transport.close(native_wait_timeout=native_wait_timeout)
        finally:
            if self._transport.closed:
                self._protocol_closed = True
