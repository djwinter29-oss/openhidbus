# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""SPI channel behavior over the generic HID transport."""

from collections.abc import Iterator
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import partial
from threading import Lock, Thread, local
from typing import Literal, NoReturn, Protocol

from openhidbus._channels import (
    ChannelLifetime,
    ChannelResetAuthorization,
    ChannelResetResult,
    HidChannel,
    _exchange_stream,
)
from openhidbus.adapter.reports import DeviceIdentity
from openhidbus.errors import (
    CompletionUnknownError,
    DeviceError,
    NotFoundError,
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
    _attach,
    _cleanup_preserving_error,
    _evidence,
)
from openhidbus.ohbp.codec import StreamHeader
from openhidbus.ohbp.codec import control_execution_failed as _control_execution_failed
from openhidbus.ohbp.codec import (
    control_rejected_before_execution as _control_rejected_before_execution,
)
from openhidbus.spi.channel import (
    SpiChannel,
    SpiClockResult,
    SpiConfigResult,
    SpiExchangeResult,
    SpiExternalSelectCoordinator,
    SpiSelectEvent,
    SpiSelectOutcome,
    SpiSelectSelection,
    SpiSettings,
)
from openhidbus.spi.commands import (
    SpiClock,
    SpiConfiguration,
    SpiExchange,
    SpiReset,
    SpiTransferResult,
)
from openhidbus.spi.info import SpiCapabilities, SpiInfo


class SpiHidAdapter(Protocol):
    identity: DeviceIdentity

    def read_spi_channel_feature(self, channel: int, *, diagnostic: bool = False) -> bytes: ...

    def _channel(self, report_id: int, max_message_size: int, operation_ms: int) -> HidChannel: ...

    def _existing_channel(self, report_id: int) -> HidChannel | None: ...

    def _fail_identity(self, error: SessionMismatchError) -> None: ...


def read_spi_info(adapter: SpiHidAdapter, channel: int, *, diagnostic: bool = False) -> SpiInfo:
    """Decode the current SPI INFO Feature report."""
    if not isinstance(channel, int) or isinstance(channel, bool) or channel < 0:
        raise ValueError("invalid SPI channel")
    if channel >= adapter.identity.spi_count:
        raise NotFoundError("SPI channel is not advertised")
    report = adapter.read_spi_channel_feature(channel, diagnostic=diagnostic)
    try:
        return SpiInfo.from_report(adapter.identity, channel, report)
    except SessionMismatchError as exc:
        adapter._fail_identity(exc)
        raise


def open_spi_channel(
    adapter: SpiHidAdapter,
    channel: int,
    expected_cs_high: int,
    *,
    no_external_selects: bool = False,
    external_select_coordinator: SpiExternalSelectCoordinator | None = None,
) -> SpiChannel:
    """Create an SPI channel from a validated INFO snapshot."""
    if no_external_selects is not True and external_select_coordinator is None:
        raise UnsupportedOperationError(
            "SPI requires a no-external-selects declaration or a coordinator"
        )
    info = read_spi_info(adapter, channel)
    return HidSpiChannel(
        adapter,
        info,
        expected_cs_high,
        no_external_selects=no_external_selects,
        external_select_coordinator=external_select_coordinator,
    )


@dataclass
class _SpiState:
    info: SpiInfo
    clock_ceiling: int | None = None
    preparation_unknown: str | None = None
    failed_control_info: SpiInfo | None = None


def _validate_spi_info(info: SpiInfo, previous: SpiInfo) -> None:
    if (
        info.session_id != previous.session_id
        or info.capabilities != replace(previous.capabilities, cs_high=info.capabilities.cs_high)
        or info.config_features != previous.config_features
        or info.operation_ms != previous.operation_ms
    ):
        raise SessionMismatchError("SPI capabilities changed; rediscovery is required")
    if previous.state == 0 and info.state == 3:
        raise SessionMismatchError("SPI clock state changed; rediscovery is required")


def _observe_spi_info(
    identity: DeviceIdentity,
    channel: int,
    transport: HidChannel,
    state: _SpiState,
    report: bytes,
) -> None:
    try:
        info = SpiInfo.from_report(identity, channel, report)
        _validate_spi_info(info, state.info)
    except SessionMismatchError as exc:
        transport.fail_session(exc)
        raise
    except ValueError:
        transport.invalidate()
        raise
    previous = state.info
    if info.state in (1, 2):
        transport.observe_info(unresolved_reset=True)
        transport.invalidate()
    elif (
        info.state != previous.state
        or info.clock_hz != previous.clock_hz
        or info.capabilities.cs_high != previous.capabilities.cs_high
        or info.settings != previous.settings
        or info.word_delay_us != previous.word_delay_us
        or info.post_transfer_delay_us != previous.post_transfer_delay_us
    ):
        transport.observe_info()
    state.info = info


def _spi_stream_info(adapter: SpiHidAdapter, channel: int) -> SpiInfo:
    """Use the active channel snapshot, reading INFO only at first use."""
    transport = adapter._existing_channel(0x41 + 2 * channel)
    if transport is not None:
        state = transport.shared_bus_state(None)
        if isinstance(state, _SpiState):
            return state.info
        if state is not None:
            raise TransportError("channel has incompatible shared state")
    info = read_spi_info(adapter, channel)
    transport = adapter._channel(
        0x41 + 2 * channel, info.capabilities.max_message_size, info.operation_ms
    )
    state = transport.shared_bus_state(_SpiState(info))
    if not isinstance(state, _SpiState):
        raise TransportError("channel has incompatible shared state")
    transport.bind_info_observer(
        partial(_observe_spi_info, adapter.identity, channel, transport, state)
    )
    return info


def _exchange_spi_stream(adapter: SpiHidAdapter, channel: int, command_stream: bytes) -> bytes:
    header = StreamHeader.decode(command_stream)
    if header.status or header.cmd not in (0x40, 0x41, 0x43):
        raise ValueError("invalid channel command stream; use the bus API for channel reset")
    info = _spi_stream_info(adapter, channel)
    transport = adapter._channel(
        0x41 + 2 * channel, info.capabilities.max_message_size, info.operation_ms
    )
    return _exchange_stream(
        transport,
        command_stream,
        partial(adapter.read_spi_channel_feature, channel),
        requires_info=header.cmd != 0x40,
    )


class HidSpiChannel:
    """Apply SPI configuration, clock, and exchange rules over HID."""

    def __init__(
        self,
        adapter: SpiHidAdapter,
        info: SpiInfo,
        expected_cs_high: int,
        *,
        no_external_selects: bool = False,
        external_select_coordinator: SpiExternalSelectCoordinator | None = None,
    ) -> None:
        if no_external_selects is not True and external_select_coordinator is None:
            raise UnsupportedOperationError(
                "SPI requires a no-external-selects declaration or a coordinator"
            )
        if (
            not isinstance(expected_cs_high, int)
            or isinstance(expected_cs_high, bool)
            or not 0 <= expected_cs_high < 1 << info.capabilities.cs_count
        ):
            raise ValueError("invalid board-wide SPI polarity mask")
        if info.state not in (0, 1, 3):
            state_error = UnsupportedOperationError("SPI channel is inhibited or resetting")
            state_error.channel_info = info
            raise state_error
        self._adapter = adapter
        self._lifetime = ChannelLifetime()
        self._expected_cs_high = expected_cs_high
        self._external_select_coordinator = external_select_coordinator
        self._coordinator_callback_state = local()
        self._coordinator_cleanup_lock = Lock()
        self._coordinator_cleanup: Future[None] | None = None
        self._coordinator_close_lock = Lock()
        self._coordinator_close_notifying = False
        self._coordinator_close_notified = False
        self._transport = adapter._channel(
            0x41 + 2 * info.channel,
            info.capabilities.max_message_size,
            info.operation_ms,
        )
        self._transport.bind_setting("spi-polarity-mask", expected_cs_high)
        if external_select_coordinator is not None:
            self._transport.bind_lifecycle(
                id(external_select_coordinator), self._notify_coordinator_event
            )
        state = self._transport.shared_bus_state(_SpiState(info))
        if not isinstance(state, _SpiState):
            raise TransportError("channel has incompatible shared state")
        try:
            _validate_spi_info(info, state.info)
        except SessionMismatchError as exc:
            self._transport.fail_session(exc)
            raise
        self._state = state
        self._transport.bind_info_observer(
            partial(_observe_spi_info, adapter.identity, info.channel, self._transport, state)
        )
        self._observed_generation = self._transport.generation()
        if info.state == 1:
            self._transport.observe_info(unresolved_reset=True)

    @property
    def _info(self) -> SpiInfo:
        return self._state.info

    @_info.setter
    def _info(self, info: SpiInfo) -> None:
        self._state.info = info

    @property
    def capabilities(self) -> SpiCapabilities:
        return self._state.info.capabilities

    @property
    def board_polarity_mask(self) -> int:
        return self._expected_cs_high

    @property
    def external_select_cleanup(self) -> Future[None] | None:
        """Return the retained external-select cleanup, if one was started."""
        with self._coordinator_cleanup_lock:
            return self._coordinator_cleanup

    def read_info(self) -> SpiInfo:
        """Read a validated snapshot without clearing recovery requirements."""
        with self._lifetime.operation(), self._transport.operation():
            try:
                info = self._read_checked_info()
            except BaseException as exc:
                self._transport.invalidate()
                if isinstance(exc, SessionMismatchError):
                    self._transport.fail_session(exc)
                raise
            if info.state in (1, 2):
                self._transport.observe_info(unresolved_reset=True)
            elif info != self._info:
                self._transport.observe_info()
            return info

    def set_clock(self, ceiling_hz: int) -> SpiClockResult:
        """Set a clock ceiling and return its verified committed rate."""
        with self._operation():
            self._recover()
            self._require_known_preparation()
            committed_hz, _ = self._prepare_clock(ceiling_hz, force=True)
            return SpiClockResult(0, committed_hz, self._info)

    def set_config(self, settings: SpiSettings) -> SpiConfigResult:
        """Apply complete settings without reserving them for later calls."""
        with self._operation():
            self._recover()
            self._require_known_preparation()
            configuration = self._configuration(settings)
            self._prepare_settings(configuration, force=True)
            return SpiConfigResult(0, settings, self._info)

    def reset(self, authorization: ChannelResetAuthorization) -> ChannelResetResult:
        """Reset this channel only with explicit stream and board evidence."""
        if not isinstance(authorization, ChannelResetAuthorization):
            raise ValueError("validated channel reset authorization is required")
        if not authorization.synchronized_history or not authorization.board_reset_safe:
            raise UnsupportedOperationError(
                "channel reset requires synchronized history and board safety"
            )
        with self._operation():
            if self._state.preparation_unknown is not None:
                raise UnsupportedOperationError(
                    "SPI control outcome is unknown; old traffic is not excluded"
                )
            before = self._read_checked_info()
            if before.state == 2:
                raise UnsupportedOperationError("SPI reset is already in progress")
            if before.capabilities.cs_high != self._expected_cs_high:
                raise UnsupportedOperationError(
                    "SPI reset conflicts with the trusted board polarity mask"
                )
            expected_state = 0 if authorization.clock_was_set else 3
            if (
                before.state == 0
                and not authorization.clock_was_set
                or before.state == 3
                and authorization.clock_was_set
            ):
                raise ValueError("reset clock history contradicts the current SPI state")
            self._notify_coordinator_event(SpiSelectEvent.CHANNEL_RESET)
            result = self._transport.exchange(
                SpiReset,
                verify_info=lambda value: self._confirm_reset(value, before, expected_state),
                recovery_reset=True,
            )
            if not isinstance(result, int) or isinstance(result, bool):
                raise TransportError("invalid SPI reset result")
            if result:
                raise DeviceError(result, 0)
            try:
                self._transport.confirm_info(
                    lambda: self._confirm_reset(result, before, expected_state)
                )
            except BaseException as exc:
                _attach(exc, "control_result", result)
                raise
            self._state.preparation_unknown = None
            self._state.clock_ceiling = None
            return ChannelResetResult(0, self._info)

    def exchange(
        self,
        chip_select: int,
        mode: int,
        lsb_first: bool,
        cs_high: bool,
        speed_hz: int | None,
        write: bytes,
        read_length: int,
        *,
        half_duplex: bool = False,
        fill: int = 0,
        settings: SpiSettings | None = None,
    ) -> SpiExchangeResult:
        with self._operation():
            self._recover()
            return self._exchange(
                chip_select,
                mode,
                lsb_first,
                cs_high,
                speed_hz,
                write,
                read_length,
                half_duplex,
                fill,
                settings,
            )

    @contextmanager
    def _operation(self) -> Iterator[None]:
        self._require_coordinator_cleanup_complete()
        if getattr(self._coordinator_callback_state, "active", False):
            raise UnsupportedOperationError(
                "external-select coordinator cannot re-enter its SPI session"
            )
        with self._lifetime.operation(), self._transport.operation():
            try:
                yield
            except (ValueError, UnsupportedOperationError):
                raise
            except BaseException as exc:
                self._transport.invalidate()
                if isinstance(exc, DeviceError) and exc.status == 0x0B and self._info.state == 0:
                    self._transport.fail_session(
                        SessionMismatchError("SPI clock state indicates a possible session change")
                    )
                _attach(exc, "_ohbp_invalidated_channel", self)
                _cleanup_preserving_error(
                    partial(self._record_error_status, exc), exc, action="SPI status read"
                )
                _cleanup_preserving_error(
                    lambda: self._notify_coordinator_event(SpiSelectEvent.EXCHANGE_ABORT),
                    exc,
                    action="SPI external-select lifecycle notification",
                )
                raise

    def _recover(self) -> None:
        self._observed_generation = self._transport.recover(
            self._refresh_status, self._observed_generation
        )
        self._state.failed_control_info = None
        if self._transport.take_info_drift():
            self._state.clock_ceiling = None

    def _require_known_preparation(self) -> None:
        if self._state.preparation_unknown is not None:
            raise UnsupportedOperationError(
                f"{self._state.preparation_unknown} outcome is unknown; channel cannot be reused"
            )

    def _configuration(self, settings: SpiSettings) -> SpiConfiguration:
        if not isinstance(settings, SpiSettings):
            raise ValueError("validated SPI settings are required")
        if settings.cs_polarity_mask != self._expected_cs_high:
            raise ValueError("SPI polarity conflicts with board wiring")
        if settings.automatic_select_disabled and self._external_select_coordinator is None:
            raise UnsupportedOperationError("external SPI selection requires a coordinator")
        settings_bits = int(settings.automatic_select_disabled) | (int(settings.three_wire) << 1)
        return SpiConfiguration(
            1,
            self._info,
            settings.cs_polarity_mask,
            settings_bits,
            settings.post_transfer_delay_us,
            settings.word_delay_us,
        )

    def _current_settings(self) -> SpiSettings:
        info = self._info
        if info.capabilities.cs_high != self._expected_cs_high:
            raise UnsupportedOperationError("SPI polarity does not match board wiring")
        return SpiSettings(
            info.capabilities.cs_high,
            automatic_select_disabled=bool(info.settings & 0x01),
            three_wire=bool(info.settings & 0x02),
            post_transfer_delay_us=info.post_transfer_delay_us,
            word_delay_us=0 if info.word_delay_us == 0xFF else info.word_delay_us,
        )

    def _exchange(
        self,
        chip_select: int,
        mode: int,
        lsb_first: bool,
        cs_high: bool,
        speed_hz: int | None,
        write: bytes,
        read_length: int,
        half_duplex: bool,
        fill: int,
        settings: SpiSettings | None,
    ) -> SpiExchangeResult:
        self._require_known_preparation()
        use_current = speed_hz is None
        speed_hz = self._info.clock_hz if speed_hz is None else speed_hz
        use_current_settings = settings is None
        if settings is None:
            settings = self._current_settings()
        configuration = self._configuration(settings)
        if settings.three_wire and write and read_length and not half_duplex:
            _reject_three_wire_full_duplex(use_current_settings)

        def make_request(seq: int) -> SpiExchange:
            return SpiExchange(
                seq,
                chip_select,
                mode,
                lsb_first,
                cs_high,
                half_duplex,
                write,
                read_length,
                replace(self.capabilities, cs_high=self._expected_cs_high),
                fill=fill,
            )

        self._transport.validate_request(make_request)
        SpiClock(
            1,
            speed_hz,
            self.capabilities.min_hz,
            self.capabilities.max_hz,
            self._info.clock_hz,
        )
        configuration_result, committed_hz, clock_result = self._prepare_exchange(
            configuration, settings, speed_hz, use_current
        )
        attribution: Literal["verified", "unverified"] = "unverified"
        try:
            selection = SpiSelectSelection(chip_select, cs_high, mode)
            prepared = False
            exchange_started = False
            try:
                if settings.automatic_select_disabled:
                    prepared = True
                    self._call_coordinator("prepare_exchange", selection)
                exchange_started = True
                response = self._transport.exchange(make_request)
                if isinstance(response, SpiTransferResult):
                    attribution = "verified"
                result = _successful_transfer(response)
                exchange_result = SpiExchangeResult(result.read_data, committed_hz)
            except BaseException as exc:
                if prepared:
                    outcome = SpiSelectOutcome(
                        selection,
                        _evidence(exc, "request_result"),
                        exc,
                        not exchange_started or bool(_evidence(exc, "request_not_submitted")),
                        isinstance(exc, CompletionUnknownError),
                        attribution,
                    )
                    self._start_coordinator_cleanup(outcome)
                raise
            if prepared:
                outcome = SpiSelectOutcome(
                    selection, exchange_result, None, False, False, attribution
                )
                self._start_coordinator_cleanup(outcome)
            return exchange_result
        except BaseException as exc:
            if configuration_result is not None:
                _attach(exc, "spi_configuration_result", configuration_result)
            if clock_result is not None:
                _attach(exc, "confirmed_clock_result", clock_result)
            raise

    def _prepare_exchange(
        self,
        configuration: SpiConfiguration,
        settings: SpiSettings,
        speed_hz: int,
        use_current: bool,
    ) -> tuple[SpiConfigResult | None, int, SpiClockResult | None]:
        """Apply settings and clock; failures carry not-submitted evidence."""
        configuration_result = None
        try:
            if self._prepare_settings(configuration):
                configuration_result = SpiConfigResult(0, settings, self._info)
            committed_hz, clock_result = self._prepare_clock(speed_hz, use_current=use_current)
        except BaseException as exc:
            _attach(exc, "bus_operation_not_submitted", True)
            if configuration_result is not None:
                _attach(exc, "spi_configuration_result", configuration_result)
            raise
        return configuration_result, committed_hz, clock_result

    def _call_coordinator(self, method: str, argument: object) -> object:
        coordinator = self._external_select_coordinator
        if coordinator is None:
            raise UnsupportedOperationError("external SPI selection requires a coordinator")
        if getattr(self._coordinator_callback_state, "active", False):
            raise UnsupportedOperationError(
                "external-select coordinator re-entered the SPI channel"
            )
        self._coordinator_callback_state.active = True
        try:
            callback = getattr(coordinator, method)
            return callback(argument)
        finally:
            self._coordinator_callback_state.active = False

    def _start_coordinator_cleanup(self, outcome: SpiSelectOutcome) -> None:
        completion: Future[None] = Future()
        with self._coordinator_cleanup_lock:
            previous = self._coordinator_cleanup
            if previous is not None and not previous.done():
                raise TransportError(
                    "external-select cleanup is still pending; channel cannot be reused"
                )
            self._coordinator_cleanup = completion
        try:
            Thread(
                target=self._run_coordinator_cleanup,
                args=(outcome, completion),
                name="openhidbus-spi-external-select-cleanup",
                daemon=True,
            ).start()
        except BaseException as exc:
            completion.set_exception(exc)

    def _run_coordinator_cleanup(self, outcome: SpiSelectOutcome, completion: Future[None]) -> None:
        try:
            self._call_coordinator("finish_exchange", outcome)
        except BaseException as exc:
            completion.set_exception(exc)
        else:
            completion.set_result(None)

    def _require_coordinator_cleanup_complete(self) -> None:
        with self._coordinator_cleanup_lock:
            completion = self._coordinator_cleanup
        if completion is None:
            return
        if not completion.done():
            raise UnsupportedOperationError(
                "external-select cleanup is still pending; channel cannot be reused"
            )
        try:
            completion.result()
        except BaseException as exc:
            error = TransportError(
                "external-select cleanup failed; physical select state is not confirmed"
            )
            raise error from exc
        with self._coordinator_cleanup_lock:
            if self._coordinator_cleanup is completion:
                self._coordinator_cleanup = None

    def _notify_coordinator_event(self, event: object) -> None:
        coordinator = self._external_select_coordinator
        if coordinator is None:
            return
        if not isinstance(event, SpiSelectEvent):
            try:
                event = SpiSelectEvent(event)
            except (TypeError, ValueError) as exc:
                raise ValueError("invalid external-select lifecycle event") from exc
        if getattr(self._coordinator_callback_state, "active", False):
            raise UnsupportedOperationError(
                "external-select coordinator re-entered the SPI session"
            )
        self._coordinator_callback_state.active = True
        try:
            coordinator.notify(event)
        finally:
            self._coordinator_callback_state.active = False

    def _prepare_clock(
        self, speed_hz: int, *, force: bool = False, use_current: bool = False
    ) -> tuple[int, SpiClockResult | None]:
        info = self._info
        clock_request = SpiClock(
            1,
            speed_hz,
            info.capabilities.min_hz,
            info.capabilities.max_hz,
            info.clock_hz,
        )
        if not force and info.state == 0 and (use_current or self._state.clock_ceiling == speed_hz):
            committed_hz = info.clock_hz
            clock_result = None
        else:
            try:
                clock = self._transport.exchange(
                    lambda seq: replace(clock_request, seq=seq),
                    verify_info=lambda result: self._confirm_clock_result(result, speed_hz),
                )
            except BaseException as exc:
                self._state.clock_ceiling = None
                result = _evidence(exc, "request_result")
                execution_failed = (
                    isinstance(result, tuple)
                    and len(result) == 2
                    and result[1] is None
                    and _control_execution_failed(result[0])
                )
                if execution_failed:
                    self._state.failed_control_info = self._info
                if (
                    not _evidence(exc, "request_not_submitted")
                    and not (
                        isinstance(result, tuple)
                        and len(result) == 2
                        and result[0] == 0
                        and isinstance(result[1], int)
                        and not isinstance(result[1], bool)
                    )
                    and not execution_failed
                    and not (
                        isinstance(result, tuple)
                        and len(result) == 2
                        and result[1] is None
                        and _control_rejected_before_execution(result[0])
                    )
                ):
                    self._state.preparation_unknown = "SPI clock"
                raise
            if not isinstance(clock, tuple) or len(clock) != 2 or clock[0]:
                if isinstance(clock, tuple) and clock and clock[0]:
                    if _control_execution_failed(clock[0]):
                        self._state.clock_ceiling = None
                        self._state.failed_control_info = self._info
                    elif clock[0] == 0x15:
                        self._state.clock_ceiling = None
                        self._state.preparation_unknown = "SPI clock"
                    raise DeviceError(clock[0], 0)
                raise TransportError("invalid SPI clock response")
            committed_hz = clock[1]
            try:
                self._transport.confirm_info(lambda: self._confirm_clock_result(clock, speed_hz))
            except BaseException as exc:
                _attach(exc, "control_result", clock)
                raise
            clock_result = SpiClockResult(0, committed_hz, self._info)
        if not isinstance(committed_hz, int) or isinstance(committed_hz, bool):
            raise TransportError("invalid SPI clock response")
        return committed_hz, clock_result

    def _confirm_clock_result(self, result: object, ceiling: int) -> None:
        if (
            not isinstance(result, tuple)
            or len(result) != 2
            or result[0] != 0
            or not isinstance(result[1], int)
        ):
            raise TransportError("invalid SPI clock response")
        self._check_clock_info(result[1])
        self._state.clock_ceiling = ceiling

    def _confirm_reset(self, result: object, before: SpiInfo, expected_state: int) -> None:
        if result != 0:
            raise TransportError("SPI reset command was not confirmed")
        info = self._transport.checked_info_read(
            lambda: read_spi_info(self._adapter, before.channel)
        )
        if (
            info.session_id != before.session_id
            or info.state != expected_state
            or info.clock_hz != before.clock_hz
            or info.capabilities != before.capabilities
            or info.config_features != before.config_features
            or info.settings != before.settings
            or info.word_delay_us != before.word_delay_us
            or info.post_transfer_delay_us != before.post_transfer_delay_us
        ):
            raise TransportError("SPI INFO does not confirm the reset")
        self._info = info

    def _record_error_status(self, error: BaseException) -> None:
        try:
            info = read_spi_info(self._adapter, self._info.channel, diagnostic=True)
        except Exception as exc:
            _attach(exc, "_ohbp_status_check_failure", True)
            if isinstance(exc, SessionMismatchError):
                self._transport.fail_session(exc)
            raise
        _attach(error, "channel_info", info)
        if self._info.state == 0 and info.state == 3:
            mismatch = SessionMismatchError("SPI clock state indicates a possible session change")
            _attach(mismatch, "_ohbp_status_check_failure", True)
            self._transport.fail_session(mismatch)
            raise mismatch

    def _read_checked_info(self) -> SpiInfo:
        previous = self._info
        info = read_spi_info(self._adapter, self._info.channel)
        _validate_spi_info(info, previous)
        return info

    def _refresh_status(self) -> None:
        previous_info = self._info
        info = self._read_checked_info()
        if info.state not in (0, 3):
            error = UnsupportedOperationError("SPI channel is inhibited or resetting")
            error.channel_info = info
            raise error
        previous = self._state.failed_control_info
        if previous is not None and (
            info.state != previous.state
            or info.clock_hz != previous.clock_hz
            or info.capabilities.cs_high != previous.capabilities.cs_high
            or info.settings != previous.settings
            or info.word_delay_us != previous.word_delay_us
            or info.post_transfer_delay_us != previous.post_transfer_delay_us
        ):
            error = UnsupportedOperationError(
                "SPI control failure: previous settings are not confirmed"
            )
            error.channel_info = info
            raise error
        if (
            info.state != previous_info.state
            or info.clock_hz != previous_info.clock_hz
            or info.capabilities.cs_high != previous_info.capabilities.cs_high
            or info.settings != previous_info.settings
            or info.word_delay_us != previous_info.word_delay_us
            or info.post_transfer_delay_us != previous_info.post_transfer_delay_us
        ):
            self._state.clock_ceiling = None
        self._info = info

    def _prepare_settings(self, configuration: SpiConfiguration, *, force: bool = False) -> bool:
        info = self._info
        expected_word_delay = configuration.word_delay_us if info.config_features & 0x10 else 0xFF
        if (
            force
            or info.capabilities.cs_high != configuration.cs_polarity_mask
            or info.settings != configuration.settings
            or info.post_transfer_delay_us != configuration.post_transfer_delay_us
            or info.word_delay_us != expected_word_delay
        ):
            try:
                response = self._transport.exchange(
                    lambda seq: replace(configuration, seq=seq),
                    verify_info=lambda result: self._confirm_configuration(result, configuration),
                )
            except BaseException as exc:
                result = _evidence(exc, "request_result")
                if _control_execution_failed(result):
                    self._state.failed_control_info = self._info
                if (
                    not _evidence(exc, "request_not_submitted")
                    and result != 0
                    and not _control_execution_failed(result)
                    and not _control_rejected_before_execution(result)
                ):
                    self._state.preparation_unknown = "SPI configuration"
                raise
            if not isinstance(response, int) or isinstance(response, bool):
                raise TransportError("invalid SPI configuration response")
            if response:
                if _control_execution_failed(response):
                    self._state.failed_control_info = self._info
                elif response == 0x15:
                    self._state.preparation_unknown = "SPI configuration"
                raise DeviceError(response, 0)
            try:
                self._transport.confirm_info(
                    lambda: self._confirm_configuration(response, configuration)
                )
            except BaseException as exc:
                _attach(exc, "control_result", response)
                raise
            return True
        return False

    def _confirm_configuration(self, result: object, configuration: SpiConfiguration) -> None:
        if result != 0:
            raise TransportError("SPI configuration command was not confirmed")
        previous = configuration.info
        info = self._transport.checked_info_read(
            lambda: read_spi_info(self._adapter, previous.channel)
        )
        expected_word_delay = configuration.word_delay_us if info.config_features & 0x10 else 0xFF
        if (
            info.session_id != previous.session_id
            or info.state != previous.state
            or info.clock_hz != previous.clock_hz
            or replace(info.capabilities, cs_high=previous.capabilities.cs_high)
            != previous.capabilities
            or info.operation_ms != previous.operation_ms
            or info.config_features != previous.config_features
            or info.capabilities.cs_high != configuration.cs_polarity_mask
            or info.settings != configuration.settings
            or info.post_transfer_delay_us != configuration.post_transfer_delay_us
            or info.word_delay_us != expected_word_delay
        ):
            raise TransportError("SPI INFO does not confirm the configuration")
        self._info = info

    def _check_clock_info(self, clock_hz: int) -> None:
        info = self._transport.checked_info_read(
            lambda: read_spi_info(self._adapter, self._info.channel)
        )
        if (
            info.session_id != self._info.session_id
            or info.state != 0
            or info.clock_hz != clock_hz
            or info.capabilities != self.capabilities
            or info.operation_ms != self._info.operation_ms
            or info.config_features != self._info.config_features
            or info.settings != self._info.settings
            or info.word_delay_us != self._info.word_delay_us
            or info.post_transfer_delay_us != self._info.post_transfer_delay_us
        ):
            raise TransportError("SPI INFO does not confirm the command")
        self._info = info

    def invalidate(self) -> None:
        with self._transport.operation():
            self._transport.invalidate()
            read_spi_info(self._adapter, self._info.channel)

    def close(self) -> None:
        self._lifetime.close()
        if self._external_select_coordinator is None:
            return
        with self._coordinator_close_lock:
            if self._coordinator_close_notified or self._coordinator_close_notifying:
                return
            self._coordinator_close_notifying = True
        try:
            self._notify_coordinator_event(SpiSelectEvent.CHANNEL_CLOSE)
        except BaseException:
            with self._coordinator_close_lock:
                self._coordinator_close_notifying = False
            raise
        with self._coordinator_close_lock:
            self._coordinator_close_notifying = False
            self._coordinator_close_notified = True


def _reject_three_wire_full_duplex(use_current_settings: bool) -> NoReturn:
    message = "three-wire SPI requires half duplex for combined exchanges"
    if not use_current_settings:
        raise ValueError(message)
    error = UnsupportedOperationError(message)
    error.bus_operation_not_submitted = True
    raise error


def _successful_transfer(result: object) -> SpiTransferResult:
    if not isinstance(result, SpiTransferResult):
        raise TransportError("invalid SPI result type")
    if result.status:
        raise DeviceError(result.status, result.write_count, result.read_data)
    return result
