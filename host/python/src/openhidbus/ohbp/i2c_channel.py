# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
# Copyright (c) 2027 Ji Dong

"""OHBP I²C transactions and explicit channel controls."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Protocol

from openhidbus._channels import (
    ChannelLifetime,
    ChannelResetAuthorization,
    ChannelResetResult,
    HidChannel,
    _exchange_stream,
)
from openhidbus.errors import (
    DeviceError,
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
    _attach,
    _cleanup_preserving_error,
)
from openhidbus.ohbp.codec import StreamHeader
from openhidbus.ohbp.i2c_address import I2cAddress
from openhidbus.ohbp.i2c_commands import I2cClock, I2cReset, I2cTransfer, I2cTransferResult
from openhidbus.ohbp.i2c_info import I2cCapabilities, I2cInfo
from openhidbus.ohbp.reports import DeviceIdentity

if TYPE_CHECKING:
    from openhidbus.ohbp.handle import Adapter


@dataclass(frozen=True)
class I2cClockResult:
    """Successful peer clock result and its verified INFO snapshot."""

    status: int
    accepted_rate_hz: int
    info: I2cInfo


class I2cChannel(Protocol):
    """A prepared channel handle supplied by a host adapter.

    Implementations must serialize shared-channel operations, validate and
    correlate responses, invalidate unsafe sessions and never retry uncertain
    operations. Raise DeviceError only for a valid peer response and
    UnsupportedOperationError only if no bus transfer was submitted. Honor
    peer-reported inhibited states before allowing subsequent operations.
    This handle does not reserve the physical bus from external users.
    """

    @property
    def capabilities(self) -> I2cCapabilities: ...

    def read_info(self) -> I2cInfo: ...

    def set_clock(self, rate_hz: int) -> I2cClockResult:
        """Set and verify a clock without reserving it for later calls."""
        ...

    def reset(self, authorization: ChannelResetAuthorization) -> ChannelResetResult: ...

    def transfer(
        self,
        address: int | I2cAddress,
        write: bytes,
        read_length: int,
        *,
        rate_hz: int | None = None,
    ) -> bytes: ...

    def transfer_counted(
        self,
        address: int | I2cAddress,
        write: bytes,
        max_read_count: int,
        *,
        rate_hz: int | None = None,
    ) -> I2cTransferResult: ...

    def probe_write(
        self, address: int | I2cAddress, *, rate_hz: int | None = None
    ) -> I2cTransferResult: ...

    def probe_read(
        self, address: int | I2cAddress, *, rate_hz: int | None = None
    ) -> I2cTransferResult: ...

    def invalidate(self) -> None:
        """Invalidate outstanding work on the channel."""
        ...

    def close(self) -> None: ...


def read_i2c_info(adapter: Adapter, channel: int, *, diagnostic: bool = False) -> I2cInfo:
    return adapter.get_i2c_info(channel, diagnostic=diagnostic)


def _validate_rate(rate_hz: int) -> None:
    if type(rate_hz) is not int or not 1 <= rate_hz <= 1_000_000:
        raise ValueError("I2C rate must be between 1 Hz and 1 MHz")


def _check_i2c_info(info: I2cInfo, binding: I2cInfo, transport: HidChannel) -> None:
    if (
        info.session_id != binding.session_id
        or info.capabilities != binding.capabilities
        or info.stretch_ms != binding.stretch_ms
        or info.operation_ms != binding.operation_ms
    ):
        error = SessionMismatchError("I2C capabilities changed; rediscovery is required")
        transport.fail_session(error)
        raise error
    if info.state == 0:
        transport.bind_setting("clock-set", True)
    elif info.state == 3 and transport.has_setting("clock-set"):
        error = SessionMismatchError("I2C clock state changed; rediscovery is required")
        transport.fail_session(error)
        raise error
    if info.state in (1, 2):
        transport.observe_info(unresolved_reset=True)


def _observe_i2c_info(
    identity: DeviceIdentity, binding: I2cInfo, transport: HidChannel, report: bytes
) -> None:
    try:
        info = I2cInfo.from_report(identity, binding.channel, report)
        _check_i2c_info(info, binding, transport)
    except ValueError:
        transport.invalidate()
        raise


def _bind_i2c_channel(adapter: Adapter, info: I2cInfo) -> HidChannel:
    transport = adapter._channel(
        0x21 + 2 * info.channel, info.capabilities.max_message_size, info.operation_ms
    )
    if info.session_id != adapter.identity.session_id:
        error = SessionMismatchError("I2C session changed; rediscovery is required")
        transport.fail_session(error)
        raise error
    try:
        transport.bind_setting(
            "i2c-capabilities", (info.capabilities, info.stretch_ms, info.operation_ms)
        )
    except ValueError as cause:
        error = SessionMismatchError("I2C capabilities changed; rediscovery is required")
        transport.fail_session(error)
        raise error from cause
    transport.bind_info_observer(partial(_observe_i2c_info, adapter.identity, info, transport))
    _check_i2c_info(info, info, transport)
    return transport


def open_i2c_channel(
    adapter: Adapter, channel: int, *, rate_hz: int | None = None
) -> HidI2cChannel:
    return HidI2cChannel(adapter, read_i2c_info(adapter, channel), rate_hz=rate_hz)


def _exchange_i2c_stream(adapter: Adapter, channel: int, command_stream: bytes) -> bytes:
    header = StreamHeader.decode(command_stream)
    if header.status or header.cmd != 0x20:
        raise ValueError("invalid channel command stream; use explicit clock/reset controls")
    engine = adapter._i2c_channel(channel)
    with engine._operation():
        engine._read_for_operation()
        return _exchange_stream(engine._transport, command_stream)


class HidI2cChannel:
    """Stateless transactions over a shared, stateful HID channel."""

    def __init__(self, adapter: Adapter, info: I2cInfo, *, rate_hz: int | None = None) -> None:
        if rate_hz is not None:
            _validate_rate(rate_hz)
        if info.state == 2:
            error = UnsupportedOperationError("I2C channel is inhibited or resetting")
            error.channel_info = info
            raise error
        self._adapter = adapter
        self._binding_info = info
        self._rate_hz = rate_hz
        self.capabilities = info.capabilities
        self._lifetime = ChannelLifetime()
        self._transport = _bind_i2c_channel(adapter, info)

    def _read_checked_info(self) -> I2cInfo:
        try:
            info = read_i2c_info(self._adapter, self._binding_info.channel)
            _check_i2c_info(info, self._binding_info, self._transport)
            return info
        except ValueError:
            self._transport.invalidate()
            raise

    def read_info(self) -> I2cInfo:
        """Read fresh INFO without clearing outstanding stream obligations."""
        with self._lifetime.operation(), self._transport.operation():
            return self._read_checked_info()

    def _read_for_operation(self, *, clock_required: bool = False) -> I2cInfo:
        def check_status() -> None:
            self._read_checked_info()

        self._transport.recover(check_status, self._transport.generation())
        info = self._read_checked_info()
        if info.state != 0 and not (clock_required and info.state == 3):
            error = UnsupportedOperationError(
                "I2C channel is not Ready; configure or reset explicitly"
            )
            error.channel_info = info
            raise error
        return info

    def set_clock(self, rate_hz: int) -> I2cClockResult:
        _validate_rate(rate_hz)
        with self._operation():
            before = self._read_for_operation(clock_required=True)

            def verify(result: object) -> I2cInfo:
                if result != (0, rate_hz):
                    raise TransportError("I2C clock command was not confirmed")
                info = self._transport.checked_info_read(self._read_checked_info)
                if info.state != 0 or info.clock_hz != rate_hz:
                    raise TransportError("I2C INFO does not confirm the command")
                return info

            info = self._transport.control(
                lambda seq: I2cClock(seq, rate_hz), verify, partial(self._verify_unchanged, before)
            )
            return I2cClockResult(0, rate_hz, info)

    def _verify_unchanged(self, before: I2cInfo) -> None:
        info = self._read_checked_info()
        if info.state != before.state or info.clock_hz != before.clock_hz:
            raise TransportError("I2C clock failure: previous settings are not confirmed")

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
                raise UnsupportedOperationError("I2C reset is already in progress")
            expected_state = 0 if authorization.clock_was_set else 3
            if before.state in (0, 3) and before.state != expected_state:
                raise ValueError("reset clock history contradicts the current I2C state")

            def verify(result: object) -> None:
                if result != 0:
                    raise TransportError("I2C reset command was not confirmed")
                info = self._transport.checked_info_read(self._read_checked_info)
                if info.state != expected_state or info.clock_hz != before.clock_hz:
                    raise TransportError("I2C INFO does not confirm the reset")

            result = self._transport.exchange(I2cReset, verify_info=verify, recovery_reset=True)
            if type(result) is not int:
                raise TransportError("invalid I2C reset result")
            if result:
                raise DeviceError(result, 0)
            try:
                self._transport.confirm_info(lambda: verify(result))
            except BaseException as error:
                _attach(error, "control_result", result)
                raise
            return ChannelResetResult(0, self._read_checked_info())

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
        if not write and not read_length:
            raise ValueError("empty transfer is not a probe")
        return self._transfer(
            lambda seq: I2cTransfer(seq, address, write, read_length, self.capabilities), rate_hz
        )

    def read_counted(
        self, address: int | I2cAddress, write: bytes = b"", *, rate_hz: int | None = None
    ) -> I2cTransferResult:
        return self.transfer_counted(
            address, write, min(256, self.capabilities.max_read), rate_hz=rate_hz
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
                seq, address, write, max_read_count, self.capabilities, count_prefixed=True
            ),
            rate_hz,
        )

    def probe_write(
        self, address: int | I2cAddress, *, rate_hz: int | None = None
    ) -> I2cTransferResult:
        return self._transfer(
            lambda seq: I2cTransfer(seq, address, b"", 0, self.capabilities), rate_hz
        )

    def probe_read(
        self, address: int | I2cAddress, *, rate_hz: int | None = None
    ) -> I2cTransferResult:
        return self._transfer(
            lambda seq: I2cTransfer(seq, address, b"", 0, self.capabilities, read_probe=True),
            rate_hz,
        )

    def _transfer(
        self, make_request: Callable[[int], I2cTransfer], rate_hz: int | None
    ) -> I2cTransferResult:
        rate = self._rate_hz if rate_hz is None else rate_hz
        if rate is not None:
            _validate_rate(rate)
        with self._operation():
            self._transport.validate_request(make_request)
            info = self._read_for_operation()
            if rate is not None and info.clock_hz != rate:
                error = UnsupportedOperationError(
                    "I2C rate does not match current INFO; call i2c_set_clock explicitly"
                )
                error.channel_info = info
                raise error
            result = self._transport.exchange(make_request)
            if not isinstance(result, I2cTransferResult):
                raise TransportError("invalid I2C result type")
            if result.status:
                raise DeviceError(result.status, result.write_count, result.read_data)
            return result

    @contextmanager
    def _operation(self) -> Iterator[None]:
        with self._lifetime.operation(), self._transport.operation():
            try:
                yield
            except (ValueError, UnsupportedOperationError):
                raise
            except BaseException as error:
                self._transport.invalidate()
                if isinstance(error, DeviceError) and error.status == 0x0B:
                    self._transport.fail_session(
                        SessionMismatchError("I2C clock state indicates a possible session change")
                    )
                _attach(error, "_ohbp_invalidated_channel", self)
                _cleanup_preserving_error(
                    partial(self._record_error_status, error), error, action="I2C status read"
                )
                raise

    def _record_error_status(self, error: BaseException) -> None:
        try:
            info = read_i2c_info(self._adapter, self._binding_info.channel, diagnostic=True)
            _check_i2c_info(info, self._binding_info, self._transport)
        except Exception as failure:
            _attach(failure, "_ohbp_status_check_failure", True)
            raise
        _attach(error, "channel_info", info)

    def invalidate(self) -> None:
        with self._transport.operation():
            self._transport.invalidate()
            self._read_checked_info()

    def close(self) -> None:
        self._lifetime.close()
