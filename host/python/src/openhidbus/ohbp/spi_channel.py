# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
# Copyright (c) 2027 Ji Dong

"""OHBP SPI transactions, explicit controls and select safety."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass, replace
from enum import Enum
from functools import partial
from threading import Lock, Thread, local
from typing import TYPE_CHECKING, Literal, Protocol

from openhidbus._channels import (
    ChannelLifetime,
    ChannelResetAuthorization,
    ChannelResetResult,
    HidChannel,
    _exchange_stream,
)
from openhidbus.errors import (
    CompletionUnknownError,
    DeviceError,
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
    _attach,
    _cleanup_preserving_error,
    _evidence,
)
from openhidbus.ohbp.codec import StreamHeader
from openhidbus.ohbp.reports import DeviceIdentity
from openhidbus.ohbp.spi_commands import (
    SpiClock,
    SpiConfiguration,
    SpiExchange,
    SpiReset,
    SpiTransferResult,
)
from openhidbus.ohbp.spi_info import SpiCapabilities, SpiInfo

if TYPE_CHECKING:
    from openhidbus.ohbp.handle import Adapter


@dataclass(frozen=True)
class SpiSettings:
    """Complete channel settings for an SPI exchange."""

    cs_polarity_mask: int
    automatic_select_disabled: bool = False
    three_wire: bool = False
    post_transfer_delay_us: int = 0
    word_delay_us: int = 0

    def __post_init__(self) -> None:
        for value, maximum in (
            (self.cs_polarity_mask, 0xFF),
            (self.post_transfer_delay_us, 0xFFFF),
            (self.word_delay_us, 0xFE),
        ):
            if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= maximum:
                raise ValueError("invalid SPI setting")
        if not isinstance(self.automatic_select_disabled, bool) or not isinstance(
            self.three_wire, bool
        ):
            raise ValueError("SPI setting flags must be booleans")


@dataclass(frozen=True)
class SpiExchangeResult:
    """Successful exchange result and accepted committed clock in Hz."""

    data: bytes
    clock_hz: int


@dataclass(frozen=True)
class SpiClockResult:
    """Successful peer clock result and its verified INFO snapshot."""

    status: int
    accepted_rate_hz: int
    info: SpiInfo


@dataclass(frozen=True)
class SpiConfigResult:
    """Successful peer configuration result and its verified INFO snapshot."""

    status: int
    accepted_settings: SpiSettings
    info: SpiInfo


@dataclass(frozen=True)
class SpiSelectSelection:
    """Selection and SPI mode needed to prepare before the first clock edge."""

    chip_select: int
    active_high: bool
    mode: int


@dataclass(frozen=True)
class SpiSelectOutcome:
    """Response attribution and transport completion evidence for the select owner.

    Verified attribution means the peer response was correlated to this request;
    it does not prove that physical SPI activity has stopped. In particular,
    ``INTERNAL`` can leave the peripheral clocking after a valid response.
    """

    selection: SpiSelectSelection
    peer_result: object | None
    error: BaseException | None
    not_submitted: bool
    completion_unknown: bool
    attribution: Literal["verified", "unverified"]


class SpiExternalSelectCoordinator(Protocol):
    """Board-specific external-select preparation and cleanup owner.

    Callbacks must not re-enter the SPI session. Preparation must establish that
    other external selects are inactive and this selection is ready at its
    requested polarity before clocks start. A successful finish must establish
    that this select is inactive and disarmed, with no pending work able to
    reassert it. For unverified or uncertain outcomes, use board-specific
    recovery; do not assume immediate deassertion is safe. Raise if safety
    cannot be established. The asynchronous finish callback may overlap session
    lifecycle notifications, including an individual channel-handle close, so
    the coordinator must synchronize its hardware access and preserve
    uncertainty across those events.
    """

    def prepare_exchange(self, selection: SpiSelectSelection) -> None:
        """Prepare selection before clocks; ``selection.mode`` is the requested mode."""
        ...

    def finish_exchange(self, outcome: SpiSelectOutcome) -> None:
        """Finish safely; return only when inactive/disarmed state is confirmed."""
        ...

    def notify(self, event: SpiSelectEvent) -> None:
        """Preserve select safety evidence across a lifecycle event."""
        ...


class SpiSelectEvent(Enum):
    """Lifecycle events that can affect external select safety."""

    EXCHANGE_ABORT = "exchange_abort"
    CHANNEL_CLOSE = "channel_close"
    CHANNEL_RESET = "channel_reset"
    SYSTEM_RESET = "system_reset"
    SESSION_CHANGE = "session_change"
    SESSION_CLOSE = "session_close"


class SpiChannel(Protocol):
    """An SPI transaction interface with separate configuration controls.

    Implementations can use :class:`SpiExchange` to encode requests and validate
    correlated responses before mapping peer failures to public errors.
    An exchange must serialize its fresh INFO check and the entire bus operation
    with all users through this adapter session. The handle does not reserve
    shared hardware from external users. Before bus activity the implementation
    must confirm session and readiness, without implicitly configuring it.
    Empty write means a read-only exchange; zero
    read length means write-only. When both counts are nonzero, half-duplex
    reads after the write; full-duplex reads while writing. The fill byte is used
    for read clocks without write data. It must not split or retry an exchange.
    Before each exchange, verify the complete configuration and polarity mask
    against trusted board wiring. If these conditions cannot be established,
    refuse the exchange before bus activity. With no settings supplied,
    preserve the current channel configuration. A ``None`` speed captures
    the current clock under the channel gate.

    Raise DeviceError only for a valid peer response and UnsupportedOperationError
    only if no bus exchange was submitted. Honor peer-reported inhibited
    states before allowing subsequent operations.
    """

    @property
    def capabilities(self) -> SpiCapabilities: ...

    @property
    def board_polarity_mask(self) -> int:
        """Return the trusted channel-wide mask, fixed for the handle's lifetime."""
        ...

    @property
    def external_select_cleanup(self) -> Future[None] | None:
        """Return the retained external-select cleanup, if one was started."""
        ...

    def read_info(self) -> SpiInfo: ...

    def set_clock(self, ceiling_hz: int) -> SpiClockResult: ...

    def set_config(self, settings: SpiSettings) -> SpiConfigResult: ...

    def reset(self, authorization: ChannelResetAuthorization) -> ChannelResetResult: ...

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
    ) -> SpiExchangeResult: ...

    def invalidate(self) -> None:
        """Invalidate outstanding work on the channel."""
        ...

    def close(self) -> None: ...


def read_spi_info(adapter: Adapter, channel: int, *, diagnostic: bool = False) -> SpiInfo:
    return adapter.get_spi_info(channel, diagnostic=diagnostic)


def _same_spi_settings(info: SpiInfo, previous: SpiInfo) -> bool:
    return (
        info.capabilities.cs_high == previous.capabilities.cs_high
        and info.settings == previous.settings
        and info.word_delay_us == previous.word_delay_us
        and info.post_transfer_delay_us == previous.post_transfer_delay_us
    )


def _check_spi_info(info: SpiInfo, binding: SpiInfo, transport: HidChannel) -> None:
    if (
        info.session_id != binding.session_id
        or info.capabilities != replace(binding.capabilities, cs_high=info.capabilities.cs_high)
        or info.config_features != binding.config_features
        or info.operation_ms != binding.operation_ms
    ):
        error = SessionMismatchError("SPI capabilities changed; rediscovery is required")
        transport.fail_session(error)
        raise error
    if info.state == 0:
        transport.bind_setting("clock-set", True)
    elif info.state == 3 and transport.has_setting("clock-set"):
        error = SessionMismatchError("SPI clock state changed; rediscovery is required")
        transport.fail_session(error)
        raise error
    if info.state in (1, 2):
        transport.observe_info(unresolved_reset=True)


def _observe_spi_info(
    identity: DeviceIdentity, binding: SpiInfo, transport: HidChannel, report: bytes
) -> None:
    try:
        info = SpiInfo.from_report(identity, binding.channel, report)
        _check_spi_info(info, binding, transport)
    except ValueError:
        transport.invalidate()
        raise


def _bind_spi_channel(adapter: Adapter, info: SpiInfo) -> HidChannel:
    transport = adapter._channel(
        0x41 + 2 * info.channel, info.capabilities.max_message_size, info.operation_ms
    )
    if info.session_id != adapter.identity.session_id:
        error = SessionMismatchError("SPI session changed; rediscovery is required")
        transport.fail_session(error)
        raise error
    try:
        transport.bind_setting(
            "spi-capabilities",
            (replace(info.capabilities, cs_high=0), info.config_features, info.operation_ms),
        )
    except ValueError as cause:
        error = SessionMismatchError("SPI capabilities changed; rediscovery is required")
        transport.fail_session(error)
        raise error from cause
    transport.bind_info_observer(partial(_observe_spi_info, adapter.identity, info, transport))
    _check_spi_info(info, info, transport)
    return transport


def open_spi_channel(
    adapter: Adapter,
    channel: int,
    expected_cs_high: int,
    *,
    no_external_selects: bool = False,
    external_select_coordinator: SpiExternalSelectCoordinator | None = None,
) -> HidSpiChannel:
    return HidSpiChannel(
        adapter,
        read_spi_info(adapter, channel),
        expected_cs_high,
        no_external_selects=no_external_selects,
        external_select_coordinator=external_select_coordinator,
    )


def _exchange_spi_stream(adapter: Adapter, channel: int, command_stream: bytes) -> bytes:
    header = StreamHeader.decode(command_stream)
    if header.status or header.cmd != 0x40:
        raise ValueError(
            "invalid channel command stream; use explicit clock/configuration/reset controls"
        )
    engine = adapter._spi_channel(channel)
    with engine._operation():
        info = engine._read_for_operation()
        settings = engine._current_settings(info)
        if settings.automatic_select_disabled:
            raise UnsupportedOperationError("raw SPI streams cannot coordinate external selects")
        if settings.three_wire and header.write_count and header.read_count:
            raise UnsupportedOperationError("three-wire SPI requires half duplex")
        return _exchange_stream(engine._transport, command_stream)


class HidSpiChannel:
    """Stateless SPI operations with a retained board/select safety binding."""

    def __init__(
        self,
        adapter: Adapter,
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
            type(expected_cs_high) is not int
            or not 0 <= expected_cs_high < 1 << info.capabilities.cs_count
        ):
            raise ValueError("invalid board-wide SPI polarity mask")
        if info.state == 2:
            error = UnsupportedOperationError("SPI channel is inhibited or resetting")
            error.channel_info = info
            raise error
        self._adapter = adapter
        self._binding_info = info
        self.capabilities = info.capabilities
        self._lifetime = ChannelLifetime()
        self._expected_cs_high = expected_cs_high
        self._external_select_coordinator = external_select_coordinator
        self._coordinator_callback_state = local()
        self._coordinator_cleanup_lock = Lock()
        self._coordinator_cleanup: Future[None] | None = None
        self._coordinator_close_lock = Lock()
        self._coordinator_close_notifying = False
        self._coordinator_close_notified = False
        self._transport = _bind_spi_channel(adapter, info)
        self._transport.bind_setting("spi-polarity-mask", expected_cs_high)
        if external_select_coordinator is not None:
            self._transport.bind_lifecycle(
                id(external_select_coordinator), self._notify_coordinator_event
            )

    @property
    def board_polarity_mask(self) -> int:
        return self._expected_cs_high

    @property
    def external_select_cleanup(self) -> Future[None] | None:
        with self._coordinator_cleanup_lock:
            return self._coordinator_cleanup

    def _read_checked_info(self) -> SpiInfo:
        try:
            info = read_spi_info(self._adapter, self._binding_info.channel)
            _check_spi_info(info, self._binding_info, self._transport)
            return info
        except ValueError:
            self._transport.invalidate()
            raise

    def read_info(self) -> SpiInfo:
        with self._lifetime.operation(), self._transport.operation():
            return self._read_checked_info()

    def _read_for_operation(self, *, clock_required: bool = False) -> SpiInfo:
        def check_status() -> None:
            self._read_checked_info()

        self._transport.recover(check_status, self._transport.generation())
        info = self._read_checked_info()
        if info.state != 0 and not (clock_required and info.state == 3):
            error = UnsupportedOperationError(
                "SPI channel is not Ready; configure or reset explicitly"
            )
            error.channel_info = info
            raise error
        return info

    def _configuration(
        self, settings: SpiSettings, info: SpiInfo, *, full_duplex: bool = False
    ) -> SpiConfiguration:
        if not isinstance(settings, SpiSettings):
            raise ValueError("validated SPI settings are required")
        if settings.cs_polarity_mask != self._expected_cs_high:
            raise ValueError("SPI polarity conflicts with board wiring")
        if settings.automatic_select_disabled and self._external_select_coordinator is None:
            raise UnsupportedOperationError("external SPI selection requires a coordinator")
        if settings.three_wire and full_duplex:
            raise ValueError("three-wire SPI requires half duplex for combined exchanges")
        return SpiConfiguration(
            1,
            info,
            settings.cs_polarity_mask,
            int(settings.automatic_select_disabled) | (int(settings.three_wire) << 1),
            settings.post_transfer_delay_us,
            settings.word_delay_us,
        )

    def _current_settings(
        self, info: SpiInfo, expected: SpiSettings | None = None, *, full_duplex: bool = False
    ) -> SpiSettings:
        if info.capabilities.cs_high != self._expected_cs_high:
            raise UnsupportedOperationError("SPI polarity does not match board wiring")
        if info.settings & 1 and self._external_select_coordinator is None:
            raise UnsupportedOperationError("external SPI selection requires a coordinator")
        current = SpiSettings(
            info.capabilities.cs_high,
            automatic_select_disabled=bool(info.settings & 1),
            three_wire=bool(info.settings & 2),
            post_transfer_delay_us=info.post_transfer_delay_us,
            word_delay_us=0 if info.word_delay_us == 0xFF else info.word_delay_us,
        )
        if expected is not None:
            self._configuration(expected, info)
            if expected != current:
                error = UnsupportedOperationError(
                    "SPI settings do not match INFO; call spi_set_config explicitly"
                )
                error.channel_info = info
                raise error
        if current.three_wire and full_duplex:
            error_type = ValueError if expected is not None else UnsupportedOperationError
            raise error_type("three-wire SPI requires half duplex for combined exchanges")
        return current

    def _verify_unchanged(self, before: SpiInfo) -> None:
        info = self._read_checked_info()
        if (
            info.state != before.state
            or info.clock_hz != before.clock_hz
            or not _same_spi_settings(info, before)
        ):
            raise TransportError("SPI control failure: previous settings are not confirmed")

    def set_clock(self, ceiling_hz: int) -> SpiClockResult:
        with self._operation():
            before = self._read_for_operation(clock_required=True)
            request = SpiClock(
                1,
                ceiling_hz,
                before.capabilities.min_hz,
                before.capabilities.max_hz,
                before.clock_hz,
            )

            def verify(result: object) -> SpiInfo:
                if (
                    not isinstance(result, tuple)
                    or len(result) != 2
                    or result[0] != 0
                    or type(result[1]) is not int
                ):
                    raise TransportError("invalid SPI clock response")
                info = self._transport.checked_info_read(self._read_checked_info)
                if (
                    info.state != 0
                    or info.clock_hz != result[1]
                    or not _same_spi_settings(info, before)
                ):
                    raise TransportError("SPI INFO does not confirm the command")
                return info

            info = self._transport.control(
                lambda seq: replace(request, seq=seq),
                verify,
                partial(self._verify_unchanged, before),
            )
            return SpiClockResult(0, info.clock_hz, info)

    def set_config(self, settings: SpiSettings) -> SpiConfigResult:
        with self._operation():
            before = self._read_for_operation(clock_required=True)
            configuration = self._configuration(settings, before)

            def verify(result: object) -> SpiInfo:
                if result != 0:
                    raise TransportError("SPI configuration command was not confirmed")
                info = self._transport.checked_info_read(self._read_checked_info)
                expected_word_delay = (
                    configuration.word_delay_us if info.config_features & 0x10 else 0xFF
                )
                if (
                    info.state != before.state
                    or info.clock_hz != before.clock_hz
                    or info.capabilities.cs_high != configuration.cs_polarity_mask
                    or info.settings != configuration.settings
                    or info.post_transfer_delay_us != configuration.post_transfer_delay_us
                    or info.word_delay_us != expected_word_delay
                ):
                    raise TransportError("SPI INFO does not confirm the configuration")
                return info

            info = self._transport.control(
                lambda seq: replace(configuration, seq=seq),
                verify,
                partial(self._verify_unchanged, before),
            )
            return SpiConfigResult(0, settings, info)

    def reset(self, authorization: ChannelResetAuthorization) -> ChannelResetResult:
        if not isinstance(authorization, ChannelResetAuthorization):
            raise ValueError("validated channel reset authorization is required")
        if not authorization.synchronized_history or not authorization.board_reset_safe:
            raise UnsupportedOperationError(
                "channel reset requires synchronized history and board safety"
            )
        with self._operation():
            before = self._read_checked_info()
            if before.state == 2:
                raise UnsupportedOperationError("SPI reset is already in progress")
            if before.capabilities.cs_high != self._expected_cs_high:
                raise UnsupportedOperationError(
                    "SPI reset conflicts with the trusted board polarity mask"
                )
            expected_state = 0 if authorization.clock_was_set else 3
            if before.state in (0, 3) and before.state != expected_state:
                raise ValueError("reset clock history contradicts the current SPI state")
            self._notify_coordinator_event(SpiSelectEvent.CHANNEL_RESET)

            def verify(result: object) -> None:
                if result != 0:
                    raise TransportError("SPI reset command was not confirmed")
                info = self._transport.checked_info_read(self._read_checked_info)
                if (
                    info.state != expected_state
                    or info.clock_hz != before.clock_hz
                    or not _same_spi_settings(info, before)
                ):
                    raise TransportError("SPI INFO does not confirm the reset")

            result = self._transport.exchange(SpiReset, verify_info=verify, recovery_reset=True)
            if type(result) is not int:
                raise TransportError("invalid SPI reset result")
            if result:
                raise DeviceError(result, 0)
            try:
                self._transport.confirm_info(lambda: verify(result))
            except BaseException as error:
                _attach(error, "control_result", result)
                raise
            return ChannelResetResult(0, self._read_checked_info())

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
            if settings is not None:
                self._configuration(
                    settings,
                    self._binding_info,
                    full_duplex=bool(write and read_length and not half_duplex),
                )
            info = self._read_for_operation()
            if speed_hz is not None:
                SpiClock(
                    1, speed_hz, info.capabilities.min_hz, info.capabilities.max_hz, info.clock_hz
                )
                if info.clock_hz > speed_hz:
                    error = UnsupportedOperationError(
                        "SPI clock exceeds requested ceiling; call spi_set_clock explicitly"
                    )
                    error.channel_info = info
                    raise error
            current = self._current_settings(
                info, settings, full_duplex=bool(write and read_length and not half_duplex)
            )
            selection = SpiSelectSelection(chip_select, cs_high, mode)
            prepared = False
            exchange_started = False
            attribution: Literal["verified", "unverified"] = "unverified"
            try:
                if current.automatic_select_disabled:
                    prepared = True
                    self._call_coordinator("prepare_exchange", selection)
                exchange_started = True
                response = self._transport.exchange(make_request)
                if not isinstance(response, SpiTransferResult):
                    raise TransportError("invalid SPI result type")
                attribution = "verified"
                if response.status:
                    raise DeviceError(response.status, response.write_count, response.read_data)
                result = SpiExchangeResult(response.read_data, info.clock_hz)
            except BaseException as error:
                if prepared:
                    self._start_coordinator_cleanup(
                        SpiSelectOutcome(
                            selection,
                            _evidence(error, "request_result"),
                            error,
                            not exchange_started or bool(_evidence(error, "request_not_submitted")),
                            isinstance(error, CompletionUnknownError),
                            attribution,
                        )
                    )
                raise
            if prepared:
                self._start_coordinator_cleanup(
                    SpiSelectOutcome(selection, result, None, False, False, attribution)
                )
            return result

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
            except BaseException as error:
                self._transport.invalidate()
                if isinstance(error, DeviceError) and error.status == 0x0B:
                    self._transport.fail_session(
                        SessionMismatchError("SPI clock state indicates a possible session change")
                    )
                _attach(error, "_ohbp_invalidated_channel", self)
                _cleanup_preserving_error(
                    partial(self._record_error_status, error), error, action="SPI status read"
                )
                _cleanup_preserving_error(
                    lambda: self._notify_coordinator_event(SpiSelectEvent.EXCHANGE_ABORT),
                    error,
                    action="SPI external-select lifecycle notification",
                )
                raise

    def _record_error_status(self, error: BaseException) -> None:
        try:
            info = read_spi_info(self._adapter, self._binding_info.channel, diagnostic=True)
            _check_spi_info(info, self._binding_info, self._transport)
        except Exception as failure:
            _attach(failure, "_ohbp_status_check_failure", True)
            raise
        _attach(error, "channel_info", info)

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
        except BaseException as error:
            completion.set_exception(error)

    def _run_coordinator_cleanup(self, outcome: SpiSelectOutcome, completion: Future[None]) -> None:
        try:
            self._call_coordinator("finish_exchange", outcome)
        except BaseException as error:
            completion.set_exception(error)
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
        except BaseException as error:
            raise TransportError(
                "external-select cleanup failed; physical select state is not confirmed"
            ) from error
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
            except (TypeError, ValueError) as error:
                raise ValueError("invalid external-select lifecycle event") from error
        if getattr(self._coordinator_callback_state, "active", False):
            raise UnsupportedOperationError(
                "external-select coordinator re-entered the SPI session"
            )
        self._coordinator_callback_state.active = True
        try:
            coordinator.notify(event)
        finally:
            self._coordinator_callback_state.active = False

    def invalidate(self) -> None:
        with self._transport.operation():
            self._transport.invalidate()
            self._read_checked_info()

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
