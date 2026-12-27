"""I²C channel behavior over the generic HID transport."""

from collections.abc import Callable
from typing import Protocol

from openhidbus.errors import DeviceError, TransportError, UnsupportedOperationError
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
            self._prepare_clock()
            result = self._transport.exchange(make_request)
        if not isinstance(result, I2cTransferResult):
            raise TransportError("invalid I2C result type")
        if result.status:
            if result.status == 0x15:
                self.invalidate()
            raise DeviceError(result.status, result.write_count, result.read_data)
        return result

    def _prepare_clock(self) -> None:
        if self._info.state == 0:
            return
        rate = self._info.clock_hz
        result = self._transport.exchange(lambda seq: I2cClock(seq, rate))
        if result != (0, rate):
            if isinstance(result, tuple) and result[0]:
                raise DeviceError(result[0], 0)
            raise TransportError("invalid I2C clock result")
        try:
            self._transport.confirm_info(self._check_clock_info)
        except Exception:
            self.invalidate()
            raise
        self._info = read_i2c_info(self._adapter, self._info.channel)

    def _check_clock_info(self) -> None:
        info = read_i2c_info(self._adapter, self._info.channel)
        if (
            info.session_id != self._info.session_id
            or info.state != 0
            or info.clock_hz != self._info.clock_hz
        ):
            raise TransportError("I2C INFO does not confirm the command")

    def invalidate(self) -> None:
        self._transport.invalidate()

    def close(self) -> None:
        return None
