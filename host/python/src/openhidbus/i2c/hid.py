"""I²C channel behavior over the generic HID transport."""

from collections.abc import Callable
from functools import partial
from typing import Protocol

from openhidbus.errors import (
    DeviceError,
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
    _cleanup_preserving_error,
)
from openhidbus.i2c.channel import I2cChannel
from openhidbus.i2c.clock import I2cClock
from openhidbus.i2c.info import I2cInfo
from openhidbus.i2c.transfer import I2cTransfer, I2cTransferResult
from openhidbus.transport.channels import HidChannel
from openhidbus.transport.protocol import DeviceIdentity


class I2cHidAdapter(Protocol):
    identity: DeviceIdentity

    def feature_report(self, report_id: int) -> bytes: ...

    def channel(
        self, report_id: int, max_message_size: int, operation_ms: int
    ) -> HidChannel: ...


def read_i2c_info(adapter: I2cHidAdapter, channel: int) -> I2cInfo:
    """Decode the current I²C INFO Feature report."""
    if not isinstance(channel, int) or isinstance(channel, bool) or channel < 0:
        raise ValueError("invalid I2C channel")
    if channel >= adapter.identity.i2c_count:
        raise ValueError("I2C channel is not advertised")
    return I2cInfo.from_report(
        adapter.identity,
        channel,
        adapter.feature_report(0x20 + 2 * channel),
    )


def open_i2c_channel(adapter: I2cHidAdapter, channel: int) -> I2cChannel:
    """Create an I²C channel from a validated INFO snapshot."""
    info = read_i2c_info(adapter, channel)
    return HidI2cChannel(adapter, info)


class HidI2cChannel:
    """Apply I²C clock, transaction, and recovery rules over HID."""

    def __init__(self, adapter: I2cHidAdapter, info: I2cInfo) -> None:
        if info.state not in (0, 3):
            raise UnsupportedOperationError("I2C channel is inhibited or resetting")
        self._adapter = adapter
        self._info = info
        self.capabilities = info.capabilities
        self._transport = adapter.channel(
            0x21 + 2 * info.channel,
            info.capabilities.max_message_size,
            info.operation_ms,
        )
        self._observed_generation = self._transport.generation()

    def transfer(self, address: int, write: bytes, read_length: int) -> bytes:
        return self._transfer(
            lambda seq: I2cTransfer(
                seq, address, write, read_length, self.capabilities
            )
        ).read_data

    def transfer_counted(
        self, address: int, write: bytes, max_read_count: int
    ) -> I2cTransferResult:
        return self._transfer(
            lambda seq: I2cTransfer(
                seq,
                address,
                write,
                max_read_count,
                self.capabilities,
                count_prefixed=True,
            )
        )

    def probe_read(self, address: int) -> I2cTransferResult:
        return self._transfer(
            lambda seq: I2cTransfer(
                seq, address, b"", 0, self.capabilities, read_probe=True
            )
        )

    def _transfer(
        self, make_request: Callable[[int], I2cTransfer]
    ) -> I2cTransferResult:
        with self._transport.operation():
            try:
                self._observed_generation = self._transport.recover(
                    self._refresh_status, self._observed_generation
                )
                self._prepare_clock()
                result = self._transport.exchange(make_request)
                if not isinstance(result, I2cTransferResult):
                    raise TransportError("invalid I2C result type")
                if result.status:
                    raise DeviceError(result.status, result.write_count, result.read_data)
                return result
            except (ValueError, UnsupportedOperationError):
                raise
            except BaseException as exc:
                self._transport.invalidate()
                if isinstance(exc, DeviceError) and exc.status == 0x0B and self._info.state == 0:
                    self._transport.fail_session(
                        SessionMismatchError("I2C clock state indicates a possible session change")
                    )
                setattr(exc, "_ohbp_invalidated_channel", self)
                _cleanup_preserving_error(
                    partial(self._record_error_status, exc), exc, action="I2C status read"
                )
                raise

    def _record_error_status(self, error: BaseException) -> None:
        try:
            info = read_i2c_info(self._adapter, self._info.channel)
        except Exception as exc:
            setattr(exc, "_ohbp_status_check_failure", True)
            if isinstance(exc, SessionMismatchError):
                self._transport.fail_session(exc)
            raise
        setattr(error, "channel_info", info)
        if self._info.state == 0 and info.state == 3:
            mismatch = SessionMismatchError("I2C clock state indicates a possible session change")
            setattr(mismatch, "_ohbp_status_check_failure", True)
            self._transport.fail_session(mismatch)
            raise mismatch

    def _refresh_status(self) -> None:
        info = read_i2c_info(self._adapter, self._info.channel)
        if info.capabilities != self.capabilities or info.operation_ms != self._info.operation_ms:
            raise SessionMismatchError("I2C capabilities changed; rediscovery is required")
        if self._info.state == 0 and info.state == 3:
            raise SessionMismatchError("I2C clock state changed; rediscovery is required")
        if info.state not in (0, 3):
            raise UnsupportedOperationError("I2C channel is inhibited or resetting")
        self._info = info

    def _prepare_clock(self) -> None:
        if self._info.state == 0:
            return
        rate = self._info.clock_hz
        result = self._transport.exchange(
            lambda seq: I2cClock(seq, rate),
            verify_info=lambda _result: self._check_clock_info(rate),
        )
        if result != (0, rate):
            if isinstance(result, tuple) and result[0]:
                raise DeviceError(result[0], 0)
            raise TransportError("invalid I2C clock result")
        self._transport.confirm_info(lambda: self._check_clock_info(rate))
        self._info = read_i2c_info(self._adapter, self._info.channel)

    def _check_clock_info(self, expected_rate: int) -> None:
        info = read_i2c_info(self._adapter, self._info.channel)
        if (
            info.session_id != self._info.session_id
            or info.state != 0
            or info.clock_hz != expected_rate
        ):
            raise TransportError("I2C INFO does not confirm the command")

    def invalidate(self) -> None:
        with self._transport.operation():
            self._transport.invalidate()
            read_i2c_info(self._adapter, self._info.channel)

    def close(self) -> None:
        return None
