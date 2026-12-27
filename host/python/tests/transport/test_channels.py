"""Concurrent live-channel behavior with a report-level fake HID endpoint."""

from collections import deque
from dataclasses import replace
from threading import Event, Thread

import pytest

from openhidbus.errors import CompletionUnknownError, TransportError
from openhidbus.i2c.info import I2cInfo
from openhidbus.spi.info import SpiInfo
from openhidbus.transport.channels import HidChannels
from openhidbus.transport.identity import DeviceIdentity
from openhidbus.transport.protocol import StreamHeader, fragment_message
from tests.fixtures import (
    i2c_info_report,
    identity_report,
    spi_info_report,
)


class ReportAdapter:
    def __init__(self, i2c_info=None, spi_info=None):
        self.i2c_infos = {0: i2c_info} if i2c_info else {}
        self.spi_infos = {0: spi_info} if spi_info else {}
        self.responses = deque()
        self.commands = []
        self._session_failed = False

    def _write_report(self, report):
        report_id = report[0]
        message = report[4:4 + report[3]]
        request = StreamHeader.decode(message)
        self.commands.append(request.cmd)

        payload = b""
        write_count = read_count = 0
        if request.cmd == 0x21:
            rate = int.from_bytes(message[10:14], "little")
            self.i2c_infos[0] = replace(
                self.i2c_infos[0], state=0, clock_hz=rate
            )
            payload = rate.to_bytes(4, "little")
        elif request.cmd == 0x43:
            info = self.spi_infos[0]
            config = message[10:15]
            self.spi_infos[0] = replace(
                info,
                capabilities=replace(info.capabilities, cs_high=config[0]),
                settings=config[1],
                post_transfer_delay_us=int.from_bytes(config[2:4], "little"),
                word_delay_us=config[4],
            )
            payload = config
        elif request.cmd == 0x41:
            rate = int.from_bytes(message[10:14], "little")
            self.spi_infos[0] = replace(
                self.spi_infos[0], state=0, clock_hz=rate
            )
            payload = rate.to_bytes(4, "little")
        elif request.cmd == 0x20:
            write_count = request.write_count
            read_count = request.read_count
            payload = bytes(read_count)
        elif request.cmd == 0x40:
            write_count = request.write_count
            read_count = request.read_count
            payload = bytes((0xA5,)) * read_count
        else:
            raise AssertionError(f"unexpected command 0x{request.cmd:02x}")

        response = StreamHeader(
            request.seq,
            request.cmd,
            0,
            write_count,
            read_count,
            request.target,
        ).encode() + payload
        info = (
            self.i2c_infos[(report_id - 0x21) // 2]
            if report_id < 0x40
            else self.spi_infos[(report_id - 0x41) // 2]
        )
        self.responses.extend(
            fragment_message(report_id, response, info.capabilities.max_message_size)
        )
        return len(report)

    def _read_report(self, size, timeout_ms):
        assert size == 64
        assert timeout_ms > 0
        return self.responses.popleft()

    def _boottime(self):
        return 0.0

    def _read_i2c_or_spi_info(self, family, channel):
        return (self.i2c_infos if family == "i2c" else self.spi_infos)[channel]

    def i2c_info(self, channel):
        return self.i2c_infos[channel]

    def spi_info(self, channel):
        return self.spi_infos[channel]


def _identity():
    return DeviceIdentity.from_report(identity_report())


def test_i2c_first_use_sets_and_verifies_clock_before_single_transfer():
    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ReportAdapter(i2c_info=info)
    channels = HidChannels(adapter, {0: info}, {}, 0)

    result = channels.i2c_channel(0).transfer(0x50, b"\x10", 0)

    assert result == b""
    assert adapter.commands == [0x21, 0x20]
    assert adapter.i2c_infos[0].state == 0
    assert adapter.i2c_infos[0].clock_hz == 100_000
    assert not adapter._session_failed


def test_spi_first_use_configures_clock_and_keeps_exchange_single():
    info = SpiInfo.from_report(_identity(), 0, spi_info_report())
    adapter = ReportAdapter(spi_info=info)
    channels = HidChannels(adapter, {}, {0: info}, 0)

    result = channels.spi_channel(0).exchange(
        0, 0, False, False, 1_000_000, b"\x9f", 1
    )

    assert result.data == b"\xa5"
    assert result.clock_hz == 1_000_000
    assert adapter.commands == [0x43, 0x41, 0x40]
    assert adapter.spi_infos[0].state == 0
    assert adapter.spi_infos[0].settings == 0
    assert not adapter._session_failed


def _prepared_i2c_channel(adapter):
    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    channels = HidChannels(adapter, {0: info}, {}, 0)
    channels._i2c_clock_ready.add(0)
    return channels.i2c_channel(0), channels


def test_short_output_write_is_completion_unknown_and_fails_session():
    class ShortWriteAdapter(ReportAdapter):
        def _write_report(self, report):
            super()._write_report(report)
            return len(report) - 1

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ShortWriteAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)

    with pytest.raises(CompletionUnknownError, match="completion is unknown"):
        channel.transfer(0x50, b"\x10", 0)

    assert adapter._session_failed
    assert adapter.commands == [0x20]


def test_malformed_input_invalidates_channel_and_blocks_reuse():
    class MalformedResponseAdapter(ReportAdapter):
        def _write_report(self, report):
            written = super()._write_report(report)
            if self.commands[-1] == 0x20:
                malformed = bytearray(self.responses[0])
                malformed[1] |= 0x80
                self.responses[0] = bytes(malformed)
            return written

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = MalformedResponseAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)

    with pytest.raises(CompletionUnknownError, match="completion is unknown"):
        channel.transfer(0x50, b"\x10", 0)
    with pytest.raises(TransportError, match="transport failure"):
        channel.transfer(0x50, b"\x10", 0)

    assert not adapter._session_failed
    assert adapter.commands == [0x20]


def test_total_wait_timeout_is_completion_unknown_without_retry():
    class ExpiringAdapter(ReportAdapter):
        ticks = iter((0.0, 40.0))

        def _boottime(self):
            return next(self.ticks)

        def _read_report(self, size, timeout_ms):
            pytest.fail("response read started after the total-wait deadline")

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ExpiringAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)

    with pytest.raises(CompletionUnknownError, match="completion is unknown") as caught:
        channel.transfer(0x50, b"\x10", 0)

    assert isinstance(caught.value.__cause__, TimeoutError)
    assert not adapter._session_failed
    assert adapter.commands == [0x20]


def test_response_dispatched_at_deadline_is_not_reported_as_timeout():
    class DeadlineResponseAdapter(ReportAdapter):
        channel_dispatcher = None
        clock_calls = 0

        def _boottime(self):
            self.clock_calls += 1
            if self.clock_calls == 1:
                return 0.0
            assert self.channel_dispatcher is not None
            self.channel_dispatcher._dispatch_input(self.responses.popleft())
            return 40.0

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = DeadlineResponseAdapter(i2c_info=info)
    channels = HidChannels(adapter, {0: info}, {}, 0)
    channels._i2c_clock_ready.add(0)
    adapter.channel_dispatcher = channels

    assert channels.i2c_channel(0).transfer(0x50, b"\x10", 0) == b""
    assert not adapter._session_failed


def test_concurrent_calls_on_the_same_channel_are_serialized():
    class BlockingAdapter(ReportAdapter):
        def __init__(self, i2c_info):
            super().__init__(i2c_info=i2c_info)
            self.first_write_started = Event()
            self.second_write_started = Event()
            self.release_first_write = Event()
            self.write_count = 0

        def _write_report(self, report):
            self.write_count += 1
            if self.write_count == 1:
                self.first_write_started.set()
                assert self.release_first_write.wait(timeout=2)
            else:
                self.second_write_started.set()
            return super()._write_report(report)

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = BlockingAdapter(info)
    channel, _ = _prepared_i2c_channel(adapter)
    failures = []

    def transfer(started=None):
        if started is not None:
            started.set()
        try:
            channel.transfer(0x50, b"\x10", 0)
        except Exception as exc:
            failures.append(exc)

    first = Thread(target=transfer)
    second_started = Event()
    second = Thread(target=transfer, args=(second_started,))
    first.start()
    assert adapter.first_write_started.wait(timeout=2)
    second.start()
    assert second_started.wait(timeout=2)
    assert not adapter.second_write_started.wait(timeout=0.05)
    adapter.release_first_write.set()
    first.join(timeout=2)
    second.join(timeout=2)

    assert not first.is_alive()
    assert not second.is_alive()
    assert not failures
    assert adapter.second_write_started.is_set()
    assert adapter.commands == [0x20, 0x20]


def test_different_channels_can_have_concurrent_requests():
    class AwaitingAdapter(ReportAdapter):
        def __init__(self, i2c_info):
            super().__init__(i2c_info=i2c_info)
            self.first_read_started = Event()
            self.both_transfers_written = Event()
            self.transfer_write_count = 0

        def _write_report(self, report):
            written = super()._write_report(report)
            request = StreamHeader.decode(report[4:4 + report[3]])
            if request.cmd == 0x20:
                self.transfer_write_count += 1
                if self.transfer_write_count == 2:
                    self.both_transfers_written.set()
            return written

        def _read_report(self, size, timeout_ms):
            self.first_read_started.set()
            if not self.both_transfers_written.wait(timeout=2):
                raise TimeoutError("second channel request was not submitted")
            return super()._read_report(size, timeout_ms)

    identity = _identity()
    info0 = I2cInfo.from_report(identity, 0, i2c_info_report())
    info1_report = bytearray(i2c_info_report())
    info1_report[0] = 0x22
    info1 = I2cInfo.from_report(identity, 1, bytes(info1_report))
    adapter = AwaitingAdapter(info0)
    adapter.i2c_infos[1] = info1
    channels = HidChannels(adapter, {0: info0, 1: info1}, {}, 0)
    channels._i2c_clock_ready.update((0, 1))
    results = {}
    failures = []

    def transfer(channel_id):
        try:
            results[channel_id] = channels.i2c_channel(channel_id).transfer(
                0x50, b"\x10", 0
            )
        except Exception as exc:
            failures.append(exc)

    first = Thread(target=transfer, args=(0,))
    second = Thread(target=transfer, args=(1,))
    first.start()
    assert adapter.first_read_started.wait(timeout=2)
    second.start()
    first.join(timeout=3)
    second.join(timeout=3)

    assert not first.is_alive()
    assert not second.is_alive()
    assert not failures
    assert results == {0: b"", 1: b""}
    assert adapter.commands == [0x20, 0x20]
    assert not adapter._session_failed
