"""Concurrent I²C and SPI channels sharing one HID interface."""

from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Event, Lock, RLock
from typing import TYPE_CHECKING

from ..errors import (
    CompletionUnknownError,
    DeviceError,
    TransportError,
    UnsupportedOperationError,
)
from ..i2c.channel import I2cChannel
from ..i2c.clock import I2cClock
from ..i2c.info import I2cInfo
from ..i2c.transfer import I2cTransfer, I2cTransferResult
from ..spi.channel import SpiChannel, SpiExchangeResult
from ..spi.clock import SpiClock
from ..spi.config import SpiConfiguration, verify_spidev_settings
from ..spi.info import SpiInfo
from ..spi.transfer import SpiExchange, SpiTransferResult
from .requests import _Request, _RequestTracker

if TYPE_CHECKING:
    from .adapter import HidAdapter


_READ_SLICE_MS = 100
_TOTAL_WAIT_ALLOWANCE_MS = 31_000


@dataclass
class _ExchangeWaiter:
    event: Event = field(default_factory=Event)
    result: object | None = None
    error: CompletionUnknownError | None = None


class HidChannels:
    """Keep sequence, ownership, and request state for one direct HID session."""

    def __init__(
        self,
        adapter: "HidAdapter",
        i2c_infos: dict[int, I2cInfo],
        spi_infos: dict[int, SpiInfo],
        expected_spi_cs_high: int,
    ) -> None:
        self._adapter = adapter
        self._i2c_infos = dict(i2c_infos)
        self._spi_infos = dict(spi_infos)
        self._expected_spi_cs_high = expected_spi_cs_high
        channels = {
            0x21 + 2 * channel: (info.capabilities.max_message_size, 0)
            for channel, info in i2c_infos.items()
        }
        channels.update({
            0x41 + 2 * channel: (info.capabilities.max_message_size, 0)
            for channel, info in spi_infos.items()
        })
        self._tracker = _RequestTracker(channels)
        self._channel_locks = {
            report_id: RLock() for report_id in channels
        }
        self._write_lock = Lock()
        self._read_lock = Lock()
        self._waiters_lock = Lock()
        self._waiters: dict[int, _ExchangeWaiter] = {}
        self._i2c_clock_ready: set[int] = set()
        self._i2c_channels: dict[int, _HidI2cChannel] = {}
        self._spi_channels: dict[int, _HidSpiChannel] = {}

    def i2c_channel(self, channel: int) -> I2cChannel:
        info = self._i2c_infos.get(channel)
        if info is None:
            raise ValueError("I2C channel is not advertised or has invalid INFO")
        return self._i2c_channels.setdefault(
            channel, _HidI2cChannel(self, info)
        )

    def spi_channel(self, channel: int) -> SpiChannel:
        info = self._spi_infos.get(channel)
        if info is None:
            raise ValueError("SPI channel is not advertised or has invalid INFO")
        return self._spi_channels.setdefault(
            channel, _HidSpiChannel(self, info, self._expected_spi_cs_high)
        )

    def exchange(
        self, report_id: int, make_request: Callable[[int], _Request]
    ) -> object:
        waiter = _ExchangeWaiter()
        with self._waiters_lock:
            if self._adapter._session_failed:
                raise TransportError("HID session failed; reopen the adapter")
            frames = self._tracker.start(report_id, make_request)
            self._waiters[report_id] = waiter
        try:
            try:
                with self._write_lock:
                    for frame in frames:
                        if waiter.event.is_set():
                            break
                        written = self._adapter._write_report(frame)
                        if written != len(frame):
                            raise OSError("short HID Output write")
            except Exception as exc:
                self._fail_session(exc)
                raise

            info = self._info_for_report(report_id)
            total_wait = (info.operation_ms + _TOTAL_WAIT_ALLOWANCE_MS) / 1000
            deadline = self._adapter._boottime() + total_wait
            while not waiter.event.is_set():
                remaining = deadline - self._adapter._boottime()
                if remaining <= 0:
                    cause = TimeoutError("HID response total-wait limit expired")
                    error = self._completion_unknown(
                        "HID response timed out; completion is unknown",
                        (report_id,),
                        cause,
                    )
                    if not self._timeout_channel(report_id, waiter, error):
                        if waiter.error is not None:
                            raise waiter.error
                        if waiter.event.is_set():
                            return waiter.result
                    raise error from cause
                try:
                    with self._read_lock:
                        if waiter.event.is_set():
                            continue
                        raw = self._adapter._read_report(
                            64, min(_READ_SLICE_MS, max(1, int(remaining * 1000)))
                        )
                        if raw:
                            self._dispatch_input(bytes(raw))
                except Exception as exc:
                    self._fail_session(exc)
                    raise

            if waiter.error is not None:
                raise waiter.error
            return waiter.result
        except BaseException as exc:
            if waiter.error is not None and exc is not waiter.error:
                raise waiter.error from exc
            if not isinstance(exc, Exception) or isinstance(
                exc, CompletionUnknownError
            ):
                raise
            error = self._completion_unknown(
                "HID request failed; completion is unknown",
                (report_id,),
                exc,
            )
            self._fail_channel(report_id, error)
            raise error from exc
        finally:
            with self._waiters_lock:
                if self._waiters.get(report_id) is waiter:
                    del self._waiters[report_id]

    def _dispatch_input(self, report: bytes) -> None:
        if len(report) != 64:
            self._fail_session(TransportError("HID Input report is not 64 bytes"))
            return
        report_id = report[0]
        try:
            result = self._tracker.feed(report)
        except TransportError as exc:
            if report_id in self._channel_locks:
                error = (
                    exc
                    if isinstance(exc, CompletionUnknownError)
                    else self._completion_unknown(
                        "HID response failed; completion is unknown",
                        (report_id,),
                        exc,
                    )
                )
                error.affected_report_ids = (report_id,)
                self._fail_channel(report_id, error)
            else:
                self._fail_session(exc)
            return
        if result is None:
            return
        completed_report_id, response = result
        with self._waiters_lock:
            waiter = self._waiters.get(completed_report_id)
            if waiter is not None and not waiter.event.is_set():
                waiter.result = response
                waiter.event.set()

    def _fail_channel(
        self, report_id: int, error: CompletionUnknownError
    ) -> None:
        with self._waiters_lock:
            self._tracker.fail_channel(report_id)
            waiter = self._waiters.get(report_id)
            if waiter is not None and not waiter.event.is_set():
                waiter.error = error
                waiter.event.set()

    def _timeout_channel(
        self,
        report_id: int,
        waiter: _ExchangeWaiter,
        error: CompletionUnknownError,
    ) -> bool:
        with self._waiters_lock:
            if waiter.event.is_set():
                return False
            self._tracker.fail_channel(report_id)
            waiter.error = error
            waiter.event.set()
            return True

    def _fail_session(self, cause: Exception) -> None:
        with self._waiters_lock:
            self._adapter._session_failed = True
            outstanding = self._tracker.fail_all()
            affected = tuple(sorted(set(outstanding) | set(self._waiters)))
            for report_id, waiter in self._waiters.items():
                if not waiter.event.is_set():
                    waiter.error = self._completion_unknown(
                        "HID session failed; completion is unknown",
                        affected or (report_id,),
                        cause,
                    )
                    waiter.event.set()

    @staticmethod
    def _completion_unknown(
        message: str,
        report_ids: tuple[int, ...],
        cause: Exception,
    ) -> CompletionUnknownError:
        error = CompletionUnknownError(message)
        error.affected_report_ids = report_ids
        error.__cause__ = cause
        return error

    def verify_i2c_clock(self, info: I2cInfo) -> None:
        report_id = 0x21 + 2 * info.channel
        try:
            self._tracker.confirm_info(
                report_id,
                lambda: self._check_i2c_info(
                    info.channel, info.session_id, info.clock_hz
                ),
            )
        except Exception:
            self._tracker.fail_channel(report_id)
            raise
        self._i2c_infos[info.channel] = self._adapter.i2c_info(info.channel)

    def verify_spi_info(
        self, channel: int, session_id: int, clock_hz: int | None = None
    ) -> SpiInfo:
        report_id = 0x41 + 2 * channel

        def verify() -> None:
            info = self._adapter._read_i2c_or_spi_info("spi", channel)
            if not isinstance(info, SpiInfo):
                raise TransportError("invalid SPI INFO type")
            if (
                info.session_id != session_id
                or info.state != 0
                or clock_hz is not None and info.clock_hz != clock_hz
            ):
                raise TransportError("SPI INFO does not confirm the command")
            verify_spidev_settings(info, self._expected_spi_cs_high)

        try:
            self._tracker.confirm_info(report_id, verify)
        except Exception:
            self._tracker.fail_channel(report_id)
            raise
        info = self._adapter.spi_info(channel)
        self._spi_infos[channel] = info
        return info

    def _check_i2c_info(self, channel: int, session_id: int, clock_hz: int) -> None:
        info = self._adapter._read_i2c_or_spi_info("i2c", channel)
        if not isinstance(info, I2cInfo):
            raise TransportError("invalid I2C INFO type")
        if info.session_id != session_id or info.state != 0 or info.clock_hz != clock_hz:
            raise TransportError("I2C INFO does not confirm the command")

    def _read_and_check_spi_settings(
        self, channel: int, session_id: int, expected_state: int
    ) -> None:
        info = self._adapter._read_i2c_or_spi_info("spi", channel)
        if not isinstance(info, SpiInfo):
            raise TransportError("invalid SPI INFO type")
        expected_word_delay = 0 if info.config_features & 0x10 else 0xFF
        if (
            info.session_id != session_id
            or info.state != expected_state
            or info.capabilities.cs_high != self._expected_spi_cs_high
            or info.settings != 0
            or info.post_transfer_delay_us != 0
            or info.word_delay_us != expected_word_delay
        ):
            raise TransportError("SPI INFO does not confirm the configuration")

    def _info_for_report(self, report_id: int) -> I2cInfo | SpiInfo:
        channel = (report_id - (0x21 if report_id < 0x40 else 0x41)) // 2
        return (
            self._i2c_infos[channel]
            if report_id < 0x40
            else self._spi_infos[channel]
        )

    def invalidate(self, report_id: int) -> None:
        self._tracker.fail_channel(report_id)


class _HidI2cChannel:
    def __init__(self, owner: HidChannels, info: I2cInfo) -> None:
        self._owner = owner
        self._info = info
        self.capabilities = info.capabilities
        self._report_id = 0x21 + 2 * info.channel

    def transfer(self, address: int, write: bytes, read_length: int) -> bytes:
        with self._owner._channel_locks[self._report_id]:
            self._prepare_clock()
            result = self._owner.exchange(
                self._report_id,
                lambda seq: I2cTransfer(
                    seq, address, write, read_length, self.capabilities
                ),
            )
        if not isinstance(result, I2cTransferResult):
            raise TransportError("invalid I2C result type")
        if result.status:
            if result.status == 0x15:
                self.invalidate()
            raise DeviceError(result.status, result.write_count, result.read_data)
        return result.read_data

    def transfer_counted(
        self, address: int, write: bytes, max_read_count: int
    ) -> I2cTransferResult:
        with self._owner._channel_locks[self._report_id]:
            self._prepare_clock()
            result = self._owner.exchange(
                self._report_id,
                lambda seq: I2cTransfer(
                    seq,
                    address,
                    write,
                    max_read_count,
                    self.capabilities,
                    count_prefixed=True,
                ),
            )
        if not isinstance(result, I2cTransferResult):
            raise TransportError("invalid I2C result type")
        if result.status:
            if result.status == 0x15:
                self.invalidate()
            raise DeviceError(result.status, result.write_count, result.read_data)
        return result

    def probe_read(self, address: int) -> I2cTransferResult:
        with self._owner._channel_locks[self._report_id]:
            self._prepare_clock()
            result = self._owner.exchange(
                self._report_id,
                lambda seq: I2cTransfer(
                    seq, address, b"", 0, self.capabilities, read_probe=True
                ),
            )
        if not isinstance(result, I2cTransferResult):
            raise TransportError("invalid I2C result type")
        if result.status:
            if result.status == 0x15:
                self.invalidate()
            raise DeviceError(result.status, result.write_count, result.read_data)
        return result

    def invalidate(self) -> None:
        self._owner.invalidate(self._report_id)

    def close(self) -> None:
        return None

    def _prepare_clock(self) -> None:
        if self._info.channel in self._owner._i2c_clock_ready:
            return
        if self._info.state != 3:
            raise UnsupportedOperationError(
                "I2C channel is not in the clean-session clock-required state"
            )
        rate = self._info.clock_hz
        result = self._owner.exchange(
            self._report_id, lambda seq: I2cClock(seq, rate)
        )
        if result != (0, rate):
            if isinstance(result, tuple) and result[0]:
                raise DeviceError(result[0], 0)
            raise TransportError("invalid I2C clock result")
        try:
            self._owner._tracker.confirm_info(
                self._report_id,
                lambda: self._owner._check_i2c_info(
                    self._info.channel, self._info.session_id, rate
                ),
            )
        except Exception:
            self.invalidate()
            raise
        self._owner._i2c_clock_ready.add(self._info.channel)
        updated_info = self._owner._adapter._read_i2c_or_spi_info(
            "i2c", self._info.channel
        )
        if not isinstance(updated_info, I2cInfo):
            self.invalidate()
            raise TransportError("invalid I2C INFO type")
        self._info = updated_info
        self._owner._i2c_infos[self._info.channel] = self._info


class _HidSpiChannel:
    def __init__(
        self, owner: HidChannels, info: SpiInfo, expected_cs_high: int
    ) -> None:
        self._owner = owner
        self._info = info
        self._expected_cs_high = expected_cs_high
        self.capabilities = info.capabilities
        self._report_id = 0x41 + 2 * info.channel

    def exchange(
        self,
        chip_select: int,
        mode: int,
        lsb_first: bool,
        cs_high: bool,
        speed_hz: int,
        write: bytes,
        read_length: int,
    ) -> SpiExchangeResult:
        with self._owner._channel_locks[self._report_id]:
            info = self._prepare_settings()
            clock = self._owner.exchange(
                self._report_id,
                lambda seq: SpiClock(
                    seq, speed_hz, info.capabilities.min_hz,
                    info.capabilities.max_hz, info.clock_hz,
                ),
            )
            if not isinstance(clock, tuple) or len(clock) != 2 or clock[0]:
                if isinstance(clock, tuple) and clock and clock[0]:
                    raise DeviceError(clock[0], 0)
                raise TransportError("invalid SPI clock response")
            info = self._owner.verify_spi_info(
                info.channel, info.session_id, clock[1]
            )
            self._info = info
            result = self._owner.exchange(
                self._report_id,
                lambda seq: SpiExchange(
                    seq, chip_select, mode, lsb_first, cs_high, False,
                    write, read_length, info.capabilities,
                ),
            )
        if not isinstance(result, SpiTransferResult):
            raise TransportError("invalid SPI result type")
        if result.status:
            if result.status == 0x15:
                self.invalidate()
            raise DeviceError(result.status, result.write_count, result.read_data)
        return SpiExchangeResult(result.read_data, clock[1])

    def _prepare_settings(self) -> SpiInfo:
        info = self._info
        expected_word_delay = 0 if info.config_features & 0x10 else 0xFF
        if (
            info.capabilities.cs_high != self._expected_cs_high
            or info.settings != 0
            or info.post_transfer_delay_us != 0
            or info.word_delay_us != expected_word_delay
        ):
            response = self._owner.exchange(
                self._report_id,
                lambda seq: SpiConfiguration(
                    seq,
                    info,
                    self._expected_cs_high,
                    0,
                    0,
                    0,
                ),
            )
            if not isinstance(response, int) or isinstance(response, bool):
                raise TransportError("invalid SPI configuration response")
            if response:
                raise DeviceError(response, 0)
            try:
                self._owner._tracker.confirm_info(
                    self._report_id,
                    lambda: self._owner._read_and_check_spi_settings(
                        info.channel, info.session_id, info.state
                    ),
                )
            except Exception:
                self.invalidate()
                raise
            info = self._owner._adapter.spi_info(info.channel)
            self._owner._spi_infos[info.channel] = info
            self._info = info
        else:
            verify_spidev_settings(info, self._expected_cs_high)
        return info

    def invalidate(self) -> None:
        self._owner.invalidate(self._report_id)

    def close(self) -> None:
        return None
