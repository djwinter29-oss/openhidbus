# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""I²C channel behavior over the generic HID transport."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from typing import Protocol

from openhidbus._channels import (
    ChannelLifetime,
    ChannelResetAuthorization,
    ChannelResetResult,
    HidChannel,
    _exchange_stream,
)
from openhidbus.adapter.reports import DeviceIdentity
from openhidbus.errors import (
    DeviceError,
    NotFoundError,
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
    _attach,
    _cleanup_preserving_error,
    _evidence,
)
from openhidbus.i2c.channel import I2cClockResult
from openhidbus.i2c.commands import (
    I2cClock,
    I2cReset,
    I2cTransfer,
    I2cTransferResult,
)
from openhidbus.i2c.info import I2cInfo
from openhidbus.i2c.validation import I2cAddress
from openhidbus.ohbp.codec import StreamHeader
from openhidbus.ohbp.codec import control_execution_failed as _control_execution_failed
from openhidbus.ohbp.codec import (
    control_rejected_before_execution as _control_rejected_before_execution,
)


class I2cHidAdapter(Protocol):
    identity: DeviceIdentity

    def read_i2c_channel_feature(self, channel: int, *, diagnostic: bool = False) -> bytes: ...

    def _channel(self, report_id: int, max_message_size: int, operation_ms: int) -> HidChannel: ...

    def _existing_channel(self, report_id: int) -> HidChannel | None: ...

    def _fail_identity(self, error: SessionMismatchError) -> None: ...


def read_i2c_info(adapter: I2cHidAdapter, channel: int, *, diagnostic: bool = False) -> I2cInfo:
    """Decode the current I²C INFO Feature report."""
    if not isinstance(channel, int) or isinstance(channel, bool) or channel < 0:
        raise ValueError("invalid I2C channel")
    if channel >= adapter.identity.i2c_count:
        raise NotFoundError("I2C channel is not advertised")
    report = adapter.read_i2c_channel_feature(channel, diagnostic=diagnostic)
    try:
        return I2cInfo.from_report(adapter.identity, channel, report)
    except SessionMismatchError as exc:
        adapter._fail_identity(exc)
        raise


def open_i2c_channel(
    adapter: I2cHidAdapter, channel: int, *, rate_hz: int | None = None
) -> "HidI2cChannel":
    """Create an I²C channel from a validated INFO snapshot."""
    if rate_hz is not None:
        _validate_rate(rate_hz)
    info = read_i2c_info(adapter, channel)
    return HidI2cChannel(adapter, info, rate_hz=rate_hz)


def _validate_rate(rate_hz: int) -> None:
    if not isinstance(rate_hz, int) or isinstance(rate_hz, bool) or not 1 <= rate_hz <= 1_000_000:
        raise ValueError("I2C rate must be between 1 Hz and 1 MHz")


@dataclass
class _I2cState:
    info: I2cInfo
    clock_confirmed: bool = False
    clock_outcome_unknown: bool = False
    failed_control_info: I2cInfo | None = None


def _validate_i2c_info(info: I2cInfo, previous: I2cInfo) -> None:
    if (
        info.session_id != previous.session_id
        or info.capabilities != previous.capabilities
        or info.stretch_ms != previous.stretch_ms
        or info.operation_ms != previous.operation_ms
    ):
        raise SessionMismatchError("I2C capabilities changed; rediscovery is required")
    if previous.state == 0 and info.state == 3:
        raise SessionMismatchError("I2C clock state changed; rediscovery is required")


def _observe_i2c_info(
    identity: DeviceIdentity,
    channel: int,
    transport: HidChannel,
    state: _I2cState,
    report: bytes,
) -> None:
    try:
        info = I2cInfo.from_report(identity, channel, report)
        _validate_i2c_info(info, state.info)
    except SessionMismatchError as exc:
        transport.fail_session(exc)
        raise
    except ValueError:
        transport.invalidate()
        raise
    if info.state in (1, 2):
        transport.observe_info(unresolved_reset=True)
        transport.invalidate()
    elif info.state != state.info.state or info.clock_hz != state.info.clock_hz:
        transport.observe_info()
    state.info = info


def _i2c_stream_info(adapter: I2cHidAdapter, channel: int) -> I2cInfo:
    """Use the active channel snapshot, reading INFO only at first use."""
    transport = adapter._existing_channel(0x21 + 2 * channel)
    if transport is not None:
        state = transport.shared_bus_state(None)
        if isinstance(state, _I2cState):
            return state.info
        if state is not None:
            raise TransportError("channel has incompatible shared state")
    info = read_i2c_info(adapter, channel)
    transport = adapter._channel(
        0x21 + 2 * channel, info.capabilities.max_message_size, info.operation_ms
    )
    state = transport.shared_bus_state(_I2cState(info))
    if not isinstance(state, _I2cState):
        raise TransportError("channel has incompatible shared state")
    transport.bind_info_observer(
        partial(_observe_i2c_info, adapter.identity, channel, transport, state)
    )
    return info


def _exchange_i2c_stream(adapter: I2cHidAdapter, channel: int, command_stream: bytes) -> bytes:
    header = StreamHeader.decode(command_stream)
    if header.status or header.cmd not in (0x20, 0x21):
        raise ValueError("invalid channel command stream; use the bus API for channel reset")
    info = _i2c_stream_info(adapter, channel)
    transport = adapter._channel(
        0x21 + 2 * channel, info.capabilities.max_message_size, info.operation_ms
    )
    return _exchange_stream(
        transport,
        command_stream,
        partial(adapter.read_i2c_channel_feature, channel),
        requires_info=header.cmd == 0x21,
    )


class HidI2cChannel:
    """Apply I²C clock, transaction, and recovery rules over HID."""

    def __init__(self, adapter: I2cHidAdapter, info: I2cInfo, *, rate_hz: int | None) -> None:
        if rate_hz is not None:
            _validate_rate(rate_hz)
        if info.state not in (0, 1, 3):
            state_error = UnsupportedOperationError("I2C channel is inhibited or resetting")
            state_error.channel_info = info
            raise state_error
        self._adapter = adapter
        self._rate_hz = rate_hz
        self._lifetime = ChannelLifetime()
        self.capabilities = info.capabilities
        self._transport = adapter._channel(
            0x21 + 2 * info.channel,
            info.capabilities.max_message_size,
            info.operation_ms,
        )
        state = self._transport.shared_bus_state(_I2cState(info))
        if not isinstance(state, _I2cState):
            raise TransportError("channel has incompatible shared state")
        try:
            _validate_i2c_info(info, state.info)
        except SessionMismatchError as exc:
            self._transport.fail_session(exc)
            raise
        self._state = state
        self._transport.bind_info_observer(
            partial(_observe_i2c_info, adapter.identity, info.channel, self._transport, state)
        )
        self._observed_generation = self._transport.generation()
        if info.state == 1:
            self._transport.observe_info(unresolved_reset=True)

    @property
    def _info(self) -> I2cInfo:
        return self._state.info

    @_info.setter
    def _info(self, info: I2cInfo) -> None:
        self._state.info = info

    def read_info(self) -> I2cInfo:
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
            elif info.state != self._info.state or info.clock_hz != self._info.clock_hz:
                self._transport.observe_info()
            return info

    def set_clock(self, rate_hz: int) -> I2cClockResult:
        """Set and verify the exact clock; later operations may change it."""
        with self._operation():
            _validate_rate(rate_hz)
            self._recover()
            self._prepare_clock(rate_hz, force=True)
            return I2cClockResult(0, rate_hz, self._info)

    def reset(self, authorization: ChannelResetAuthorization) -> ChannelResetResult:
        """Reset this channel only with explicit stream and board evidence."""
        if not isinstance(authorization, ChannelResetAuthorization):
            raise ValueError("validated channel reset authorization is required")
        if not authorization.synchronized_history or not authorization.board_reset_safe:
            raise UnsupportedOperationError(
                "channel reset requires synchronized history and board safety"
            )
        with self._operation():
            if self._state.clock_outcome_unknown:
                raise UnsupportedOperationError(
                    "I2C clock outcome is unknown; old traffic is not excluded"
                )
            before = self._read_checked_info()
            if before.state == 2:
                raise UnsupportedOperationError("I2C reset is already in progress")
            expected_state = 0 if authorization.clock_was_set else 3
            if (
                before.state == 0
                and not authorization.clock_was_set
                or before.state == 3
                and authorization.clock_was_set
            ):
                raise ValueError("reset clock history contradicts the current I2C state")
            result = self._transport.exchange(
                I2cReset,
                verify_info=lambda value: self._confirm_reset(
                    value,
                    before,
                    expected_state,
                ),
                recovery_reset=True,
            )
            if not isinstance(result, int) or isinstance(result, bool):
                raise TransportError("invalid I2C reset result")
            if result:
                raise DeviceError(result, 0)
            try:
                self._transport.confirm_info(
                    lambda: self._confirm_reset(result, before, expected_state)
                )
            except BaseException as exc:
                _attach(exc, "control_result", result)
                raise
            self._state.clock_confirmed = authorization.clock_was_set
            return ChannelResetResult(0, self._info)

    def transfer(
        self,
        address: int | I2cAddress,
        write: bytes,
        read_length: int,
        *,
        rate_hz: int | None = None,
    ) -> bytes:
        return self.transfer_result(address, write, read_length, rate_hz=rate_hz).read_data

    def transfer_result(
        self,
        address: int | I2cAddress,
        write: bytes,
        read_length: int,
        *,
        rate_hz: int | None = None,
    ) -> I2cTransferResult:
        """Perform one native transaction and retain its successful progress."""
        if write == b"" and read_length == 0:
            raise ValueError("empty transfer is not a probe")
        return self._transfer(
            lambda seq: I2cTransfer(seq, address, write, read_length, self.capabilities),
            rate_hz=rate_hz,
        )

    def read_counted(
        self,
        address: int | I2cAddress,
        write: bytes = b"",
        *,
        rate_hz: int | None = None,
    ) -> I2cTransferResult:
        """Perform one count-prefixed read using the advertised capacity."""
        return self.transfer_counted(
            address,
            write,
            min(256, self.capabilities.max_read),
            rate_hz=rate_hz,
        )

    def transfer_counted(
        self,
        address: int | I2cAddress,
        write: bytes,
        max_read_count: int,
        *,
        rate_hz: int | None = None,
    ) -> I2cTransferResult:
        return self._transfer(
            lambda seq: I2cTransfer(
                seq,
                address,
                write,
                max_read_count,
                self.capabilities,
                count_prefixed=True,
            ),
            rate_hz=rate_hz,
        )

    def probe_write(
        self,
        address: int | I2cAddress,
        *,
        rate_hz: int | None = None,
    ) -> I2cTransferResult:
        return self._transfer(
            lambda seq: I2cTransfer(seq, address, b"", 0, self.capabilities),
            rate_hz=rate_hz,
        )

    def probe_read(
        self,
        address: int | I2cAddress,
        *,
        rate_hz: int | None = None,
    ) -> I2cTransferResult:
        return self._transfer(
            lambda seq: I2cTransfer(seq, address, b"", 0, self.capabilities, read_probe=True),
            rate_hz=rate_hz,
        )

    def _transfer(
        self,
        make_request: Callable[[int], I2cTransfer],
        *,
        rate_hz: int | None,
    ) -> I2cTransferResult:
        with self._operation():
            if rate_hz is not None:
                _validate_rate(rate_hz)
            self._transport.validate_request(make_request)
            self._recover()
            requested_rate = rate_hz if rate_hz is not None else self._rate_hz
            try:
                clock_result = self._prepare_clock(
                    self._info.clock_hz if requested_rate is None else requested_rate,
                    use_current=requested_rate is None,
                )
            except BaseException as exc:
                _attach(exc, "bus_operation_not_submitted", True)
                raise
            try:
                result = self._transport.exchange(make_request)
                if not isinstance(result, I2cTransferResult):
                    raise TransportError("invalid I2C result type")
                if result.status:
                    raise DeviceError(result.status, result.write_count, result.read_data)
                return result
            except BaseException as exc:
                if clock_result is not None:
                    _attach(exc, "confirmed_clock_result", clock_result)
                raise

    @contextmanager
    def _operation(self) -> Iterator[None]:
        with self._lifetime.operation(), self._transport.operation():
            try:
                yield
            except (ValueError, UnsupportedOperationError):
                raise
            except BaseException as exc:
                self._transport.invalidate()
                if isinstance(exc, DeviceError) and exc.status == 0x0B and self._info.state == 0:
                    self._transport.fail_session(
                        SessionMismatchError("I2C clock state indicates a possible session change")
                    )
                _attach(exc, "_ohbp_invalidated_channel", self)
                _cleanup_preserving_error(
                    partial(self._record_error_status, exc), exc, action="I2C status read"
                )
                raise

    def _recover(self) -> None:
        self._observed_generation = self._transport.recover(
            self._refresh_status, self._observed_generation
        )
        self._state.failed_control_info = None
        if self._transport.take_info_drift():
            self._state.clock_confirmed = False

    def _record_error_status(self, error: BaseException) -> None:
        try:
            info = read_i2c_info(self._adapter, self._info.channel, diagnostic=True)
        except Exception as exc:
            _attach(exc, "_ohbp_status_check_failure", True)
            if isinstance(exc, SessionMismatchError):
                self._transport.fail_session(exc)
            raise
        _attach(error, "channel_info", info)
        if self._info.state == 0 and info.state == 3:
            mismatch = SessionMismatchError("I2C clock state indicates a possible session change")
            _attach(mismatch, "_ohbp_status_check_failure", True)
            self._transport.fail_session(mismatch)
            raise mismatch

    def _read_checked_info(self) -> I2cInfo:
        previous = self._info
        info = read_i2c_info(self._adapter, self._info.channel)
        _validate_i2c_info(info, previous)
        return info

    def _refresh_status(self) -> None:
        previous_info = self._info
        info = self._read_checked_info()
        if info.state not in (0, 3):
            error = UnsupportedOperationError("I2C channel is inhibited or resetting")
            error.channel_info = info
            raise error
        previous = self._state.failed_control_info
        if previous is not None and (
            info.state != previous.state or info.clock_hz != previous.clock_hz
        ):
            error = UnsupportedOperationError(
                "I2C clock failure: previous settings are not confirmed"
            )
            error.channel_info = info
            raise error
        if info.state != previous_info.state or info.clock_hz != previous_info.clock_hz:
            self._state.clock_confirmed = False
        self._info = info

    def _prepare_clock(
        self, rate: int, *, force: bool = False, use_current: bool = False
    ) -> I2cClockResult | None:
        if self._state.clock_outcome_unknown:
            raise UnsupportedOperationError(
                "I2C clock outcome is unknown; channel cannot be reused"
            )
        if (
            not force
            and self._info.state == 0
            and (use_current or self._state.clock_confirmed)
            and self._info.clock_hz == rate
        ):
            return None
        try:
            result = self._transport.exchange(
                lambda seq: I2cClock(seq, rate),
                verify_info=lambda result: self._confirm_clock(result, rate),
            )
        except BaseException as exc:
            self._state.clock_confirmed = False
            result = _evidence(exc, "request_result")
            execution_failed = (
                isinstance(result, tuple)
                and len(result) == 2
                and result[1] is None
                and _control_execution_failed(result[0])
            )
            if execution_failed:
                self._state.failed_control_info = self._info
            self._state.clock_outcome_unknown = (
                not _evidence(exc, "request_not_submitted")
                and result != (0, rate)
                and not execution_failed
                and not (
                    isinstance(result, tuple)
                    and len(result) == 2
                    and result[1] is None
                    and _control_rejected_before_execution(result[0])
                )
            )
            raise
        if result != (0, rate):
            if isinstance(result, tuple) and result[0]:
                if _control_execution_failed(result[0]):
                    self._state.clock_confirmed = False
                    self._state.failed_control_info = self._info
                elif result[0] == 0x15:
                    self._state.clock_confirmed = False
                    self._state.clock_outcome_unknown = True
                raise DeviceError(result[0], 0)
            raise TransportError("invalid I2C clock result")
        try:
            self._transport.confirm_info(lambda: self._confirm_clock(result, rate))
        except BaseException as exc:
            _attach(exc, "control_result", result)
            raise
        return I2cClockResult(0, rate, self._info)

    def _confirm_clock(self, result: object, expected_rate: int) -> None:
        if result != (0, expected_rate):
            raise TransportError("I2C clock command was not confirmed")
        info = self._transport.checked_info_read(
            lambda: read_i2c_info(self._adapter, self._info.channel)
        )
        if (
            info.session_id != self._info.session_id
            or info.state != 0
            or info.clock_hz != expected_rate
            or info.capabilities != self.capabilities
            or info.stretch_ms != self._info.stretch_ms
            or info.operation_ms != self._info.operation_ms
        ):
            raise TransportError("I2C INFO does not confirm the command")
        self._info = info
        self._state.clock_confirmed = True

    def _confirm_reset(self, result: object, before: I2cInfo, expected_state: int) -> None:
        if result != 0:
            raise TransportError("I2C reset command was not confirmed")
        info = self._transport.checked_info_read(
            lambda: read_i2c_info(self._adapter, before.channel)
        )
        if (
            info.session_id != before.session_id
            or info.state != expected_state
            or info.clock_hz != before.clock_hz
            or info.capabilities != before.capabilities
            or info.stretch_ms != before.stretch_ms
            or info.operation_ms != before.operation_ms
        ):
            raise TransportError("I2C INFO does not confirm the reset")
        self._info = info

    def invalidate(self) -> None:
        with self._transport.operation():
            self._transport.invalidate()
            read_i2c_info(self._adapter, self._info.channel)

    def close(self) -> None:
        self._lifetime.close()
