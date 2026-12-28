"""Concurrent live-channel behavior with a report-level fake HID endpoint."""

from collections import deque
from dataclasses import replace
from threading import Event, Thread

import pytest

from openhidbus.codecs import DeviceIdentity, StreamHeader, fragment_message
from openhidbus.errors import (
    CompletionUnknownError,
    DeviceError,
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
)
from openhidbus.i2c import SMBus
from openhidbus.i2c.clock import I2cClock
from openhidbus.i2c.host_channel import HidI2cChannel
from openhidbus.i2c.info import I2cInfo
from openhidbus.session.channels import HidChannels
from openhidbus.spi import SpiDev
from openhidbus.spi.host_channel import HidSpiChannel
from openhidbus.spi.info import SpiInfo
from tests.fixtures import (
    i2c_info_report,
    identity_report,
    spi_info_report,
)


class ReportAdapter:
    def __init__(self, i2c_info=None, spi_info=None):
        self.i2c_infos = self._i2c_infos = {0: i2c_info} if i2c_info else {}
        self.spi_infos = self._spi_infos = {0: spi_info} if spi_info else {}
        self.responses = deque()
        self.commands = []
        self.feature_reads = []
        self.identity = _identity()
        self._channels = HidChannels(self)

    def channel(self, report_id, max_message_size, operation_ms):
        return self._channels.channel(report_id, max_message_size, operation_ms)

    def feature_report(self, report_id):
        self.feature_reads.append(report_id)
        if report_id < 0x40:
            channel = (report_id - 0x20) // 2
            info = self.i2c_infos[channel]
            report = bytearray(i2c_info_report())
            report[0] = 0x20 + 2 * channel
            report[1] = info.state
            report[8:12] = info.clock_hz.to_bytes(4, "little")
            return bytes(report)
        channel = (report_id - 0x40) // 2
        info = self.spi_infos[channel]
        report = bytearray(spi_info_report())
        report[0] = 0x40 + 2 * channel
        report[1] = info.state
        report[8:12] = info.clock_hz.to_bytes(4, "little")
        report[29:34] = bytes((
            info.capabilities.cs_high,
            info.settings,
            info.word_delay_us,
            *info.post_transfer_delay_us.to_bytes(2, "little"),
        ))
        return bytes(report)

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

def _identity():
    return DeviceIdentity.from_report(identity_report())


def test_i2c_first_use_sets_and_verifies_clock_before_single_transfer():
    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ReportAdapter(i2c_info=info)
    result = HidI2cChannel(adapter, info).transfer(0x50, b"\x10", 0)

    assert result == b""
    assert adapter.commands == [0x21, 0x20]
    assert adapter.i2c_infos[0].state == 0
    assert adapter.i2c_infos[0].clock_hz == 100_000
    assert not adapter._channels._session_failed


def test_spi_first_use_configures_clock_and_keeps_exchange_single():
    info = SpiInfo.from_report(_identity(), 0, spi_info_report())
    info = replace(info, state=3)
    adapter = ReportAdapter(spi_info=info)

    result = HidSpiChannel(adapter, info, 0).exchange(
        0, 0, False, False, 1_000_000, b"\x9f", 1
    )

    assert result.data == b"\xa5"
    assert result.clock_hz == 1_000_000
    assert adapter.commands == [0x43, 0x41, 0x40]
    assert adapter.spi_infos[0].state == 0
    assert adapter.spi_infos[0].settings == 0
    assert not adapter._channels._session_failed


def test_spi_existing_clock_does_not_skip_speed_validation():
    info = SpiInfo.from_report(_identity(), 0, spi_info_report())
    info = replace(info, state=0, clock_hz=info.capabilities.max_hz)
    adapter = ReportAdapter(spi_info=info)
    with pytest.raises(ValueError, match="clock"):
        HidSpiChannel(adapter, info, 0).exchange(
            0, 0, False, False, 2**40, b"\x9f", 1
        )
    assert 0x40 not in adapter.commands


def _prepared_i2c_channel(adapter):
    adapter.i2c_infos[0] = replace(adapter.i2c_infos[0], state=0)
    channel = HidI2cChannel(adapter, adapter.i2c_infos[0])
    return channel, adapter._channels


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

    assert adapter._channels._session_failed
    assert adapter.commands == [0x20]


def test_malformed_input_is_reported_again_on_explicit_next_operation():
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
    with pytest.raises(CompletionUnknownError):
        channel.transfer(0x50, b"\x10", 0)

    assert not adapter._channels._session_failed
    assert adapter.commands == [0x20, 0x20]


def test_user_can_issue_another_i2c_operation_after_transport_failure():
    class MalformedOnceAdapter(ReportAdapter):
        def _write_report(self, report):
            written = super()._write_report(report)
            if self.commands == [0x20]:
                malformed = bytearray(self.responses[0])
                malformed[1] |= 0x80
                self.responses[0] = bytes(malformed)
            return written

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = MalformedOnceAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)
    with SMBus(channel) as bus:
        with pytest.raises(CompletionUnknownError) as caught:
            bus.write_byte(0x50, 0x10)
        assert adapter.commands == [0x20]
        assert caught.value.channel_info.state == 0
        assert adapter.feature_reads == [0x20]
        bus.write_byte(0x50, 0x20)
    assert adapter.commands == [0x20, 0x20]
    assert adapter.feature_reads == [0x20, 0x20]


def test_successful_i2c_transfers_do_not_read_status_between_operations():
    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ReportAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)
    with SMBus(channel) as bus:
        bus.write_byte(0x50, 0x10)
        bus.write_byte(0x50, 0x20)
    assert adapter.commands == [0x20, 0x20]
    assert adapter.feature_reads == []


def test_each_handle_checks_status_after_a_shared_channel_failure():
    class MalformedOnceAdapter(ReportAdapter):
        def _write_report(self, report):
            written = super()._write_report(report)
            if self.commands == [0x20]:
                malformed = bytearray(self.responses[0])
                malformed[1] |= 0x80
                self.responses[0] = bytes(malformed)
            return written

    info = replace(I2cInfo.from_report(_identity(), 0, i2c_info_report()), state=0)
    adapter = MalformedOnceAdapter(i2c_info=info)
    first = HidI2cChannel(adapter, info)
    second = HidI2cChannel(adapter, info)
    with pytest.raises(CompletionUnknownError):
        first.transfer(0x50, b"\x10", 0)
    assert adapter.feature_reads == [0x20]
    assert second.transfer(0x50, b"\x20", 0) == b""
    assert adapter.feature_reads == [0x20, 0x20]
    assert first.transfer(0x50, b"\x30", 0) == b""
    assert adapter.feature_reads == [0x20, 0x20, 0x20]


def test_device_error_reports_status_and_does_not_retry():
    class NackOnceAdapter(ReportAdapter):
        def _write_report(self, report):
            written = super()._write_report(report)
            if self.commands == [0x20]:
                request = StreamHeader.decode(report[4:4 + report[3]])
                message = StreamHeader(
                    request.seq, request.cmd, 0x10, 0, 0, request.target
                ).encode()
                self.responses.clear()
                self.responses.extend(
                    fragment_message(report[0], message, info.capabilities.max_message_size)
                )
            return written

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = NackOnceAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)
    with SMBus(channel) as bus:
        with pytest.raises(DeviceError) as caught:
            bus.write_byte(0x50, 0x10)
        assert caught.value.status == 0x10
        assert caught.value.channel_info.state == 0
        assert adapter.commands == [0x20]
        assert adapter.feature_reads == [0x20]
        bus.write_byte(0x50, 0x20)
    assert adapter.commands == [0x20, 0x20]


def test_failed_status_read_preserves_error_and_next_call_checks_again():
    class StatusFailureAdapter(ReportAdapter):
        fail_status = True

        def _write_report(self, report):
            written = super()._write_report(report)
            if self.commands == [0x20]:
                malformed = bytearray(self.responses[0])
                malformed[1] |= 0x80
                self.responses[0] = bytes(malformed)
            return written

        def feature_report(self, report_id):
            if self.fail_status:
                raise OSError("status unavailable")
            return super().feature_report(report_id)

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = StatusFailureAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)
    with SMBus(channel) as bus:
        with pytest.raises(CompletionUnknownError) as caught:
            bus.write_byte(0x50, 0x10)
        assert isinstance(caught.value.cleanup_errors[0], OSError)
        assert adapter.commands == [0x20]
        with pytest.raises(CompletionUnknownError):
            bus.write_byte(0x50, 0x20)
        assert adapter.commands == [0x20]
        adapter.fail_status = False
        bus.write_byte(0x50, 0x20)
    assert adapter.commands == [0x20, 0x20]


def test_inhibited_status_is_reported_without_reset_or_further_output():
    class InhibitedAdapter(ReportAdapter):
        def _write_report(self, report):
            written = super()._write_report(report)
            if self.commands == [0x20]:
                self.i2c_infos[0] = replace(self.i2c_infos[0], state=1)
                malformed = bytearray(self.responses[0])
                malformed[1] |= 0x80
                self.responses[0] = bytes(malformed)
            return written

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = InhibitedAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)
    with SMBus(channel) as bus:
        with pytest.raises(CompletionUnknownError) as caught:
            bus.write_byte(0x50, 0x10)
        assert caught.value.channel_info.state == 1
        with pytest.raises(UnsupportedOperationError, match="inhibited"):
            bus.write_byte(0x50, 0x20)
        assert adapter.commands == [0x20]
        adapter.i2c_infos[0] = replace(adapter.i2c_infos[0], state=0)
        bus.write_byte(0x50, 0x30)
    assert adapter.commands == [0x20, 0x20]


def test_session_mismatch_during_error_status_is_preserved_and_stops_output():
    class ChangedSessionAdapter(ReportAdapter):
        def _write_report(self, report):
            written = super()._write_report(report)
            malformed = bytearray(self.responses[0])
            malformed[1] |= 0x80
            self.responses[0] = bytes(malformed)
            return written

        def feature_report(self, report_id):
            report = bytearray(super().feature_report(report_id))
            report[4:6] = (self.identity.session_id + 1).to_bytes(2, "little")
            return bytes(report)

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ChangedSessionAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)
    with SMBus(channel) as bus:
        with pytest.raises(CompletionUnknownError) as caught:
            bus.write_byte(0x50, 0x10)
        assert isinstance(caught.value.cleanup_errors[0], SessionMismatchError)
        with pytest.raises(SessionMismatchError):
            bus.write_byte(0x50, 0x20)
    assert adapter.commands == [0x20]


def test_session_mismatch_requires_rediscovery_on_all_channels():
    identity = _identity()
    info0 = replace(I2cInfo.from_report(identity, 0, i2c_info_report()), state=0)
    report1 = bytearray(i2c_info_report())
    report1[0] = 0x22
    info1 = replace(I2cInfo.from_report(identity, 1, bytes(report1)), state=0)
    adapter = ReportAdapter(i2c_info=info0)
    adapter.i2c_infos[1] = info1
    channels = [HidI2cChannel(adapter, info) for info in (info0, info1)]
    adapter._channels._fail_session(SessionMismatchError("session changed"))
    for channel in channels:
        with pytest.raises(SessionMismatchError, match="rediscovery"):
            channel.transfer(0x50, b"\x10", 0)
    assert adapter.commands == []


def test_spi_user_can_issue_another_operation_after_transport_failure():
    class MalformedOnceAdapter(ReportAdapter):
        def _write_report(self, report):
            written = super()._write_report(report)
            if self.commands.count(0x40) == 1 and self.commands[-1] == 0x40:
                malformed = bytearray(self.responses[0])
                malformed[1] |= 0x80
                self.responses[0] = bytes(malformed)
            return written

    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = MalformedOnceAdapter(spi_info=info)
    with SpiDev(HidSpiChannel(adapter, info, 0), 0) as spi:
        spi.max_speed_hz = 1_000_000
        with pytest.raises(CompletionUnknownError) as caught:
            spi.xfer([0x9F])
        assert caught.value.channel_info.state == 0
        assert adapter.commands.count(0x40) == 1
        assert spi.xfer([0x00]) == [0xA5]
    assert adapter.commands.count(0x40) == 2


@pytest.mark.parametrize("command", [0x43, 0x41])
def test_uncertain_spi_preparation_is_not_replayed_when_info_confirms_it(command):
    class MalformedPreparationAdapter(ReportAdapter):
        def _write_report(self, report):
            written = super()._write_report(report)
            if self.commands[-1] == command and self.commands.count(command) == 1:
                malformed = bytearray(self.responses[0])
                malformed[1] |= 0x80
                self.responses[0] = bytes(malformed)
            return written

    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = MalformedPreparationAdapter(spi_info=info)
    with SpiDev(HidSpiChannel(adapter, info, 0), 0) as spi:
        spi.max_speed_hz = 1_000_000
        with pytest.raises(CompletionUnknownError):
            spi.xfer([0x9F])
        assert adapter.commands.count(command) == 1
        assert spi.xfer([0x00]) == [0xA5]
    assert adapter.commands.count(command) == 1


def test_uncertain_i2c_clock_is_not_replayed_when_info_reports_ready():
    class MalformedClockAdapter(ReportAdapter):
        def _write_report(self, report):
            written = super()._write_report(report)
            if self.commands == [0x21]:
                malformed = bytearray(self.responses[0])
                malformed[1] |= 0x80
                self.responses[0] = bytes(malformed)
            return written

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = MalformedClockAdapter(i2c_info=info)
    with SMBus(HidI2cChannel(adapter, info)) as bus:
        with pytest.raises(CompletionUnknownError):
            bus.write_byte(0x50, 0x10)
        assert adapter.commands == [0x21]
        bus.write_byte(0x50, 0x20)
    assert adapter.commands == [0x21, 0x20]


def test_interrupted_i2c_info_check_can_be_completed_on_next_call(monkeypatch):
    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ReportAdapter(i2c_info=info)
    channel = HidI2cChannel(adapter, info)
    confirm_info = channel._transport.confirm_info

    def interrupt(_verify):
        raise KeyboardInterrupt()

    monkeypatch.setattr(channel._transport, "confirm_info", interrupt)
    with SMBus(channel) as bus:
        with pytest.raises(KeyboardInterrupt):
            bus.write_byte(0x50, 0x10)
        assert adapter.commands == [0x21]
        monkeypatch.setattr(channel._transport, "confirm_info", confirm_info)
        bus.write_byte(0x50, 0x20)
    assert adapter.commands == [0x21, 0x20]


@pytest.mark.parametrize("command", [0x43, 0x41])
def test_interrupted_spi_info_check_can_be_completed_on_next_call(monkeypatch, command):
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0)
    confirm_info = channel._transport.confirm_info

    def interrupt_once(verify):
        if adapter.commands[-1] == command:
            raise KeyboardInterrupt()
        return confirm_info(verify)

    monkeypatch.setattr(channel._transport, "confirm_info", interrupt_once)
    with SpiDev(channel, 0) as spi:
        spi.max_speed_hz = 1_000_000
        with pytest.raises(KeyboardInterrupt):
            spi.xfer([0x9F])
        assert adapter.commands.count(command) == 1
        monkeypatch.setattr(channel._transport, "confirm_info", confirm_info)
        assert spi.xfer([0x00]) == [0xA5]
    assert adapter.commands.count(command) == 1


def test_pending_info_must_be_verified_before_reuse():
    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ReportAdapter(i2c_info=info)
    transport = adapter.channel(0x21, info.capabilities.max_message_size, info.operation_ms)
    assert transport.exchange(lambda seq: I2cClock(seq, 100_000)) == (0, 100_000)
    checks = []

    def verify():
        checks.append(True)
        if len(checks) == 1:
            raise TransportError("INFO unavailable")

    with pytest.raises(TransportError):
        transport.confirm_info(verify)
    def read_status():
        adapter.feature_report(0x20)

    transport.recover(read_status, transport.generation())
    assert len(checks) == 2
    assert HidI2cChannel(adapter, adapter.i2c_infos[0]).transfer(0x50, b"\x10", 0) == b""


def test_interface_failure_notifies_both_waiters_and_allows_later_calls():
    class FailedReadAdapter(ReportAdapter):
        def __init__(self, i2c_info):
            super().__init__(i2c_info=i2c_info)
            self.both_written = Event()
            self.fail_read = True

        def _write_report(self, report):
            result = super()._write_report(report)
            if len(self.commands) == 2:
                self.both_written.set()
            return result

        def _read_report(self, size, timeout_ms):
            if self.fail_read:
                assert self.both_written.wait(timeout=2)
                self.fail_read = False
                raise OSError("HID read failed")
            return super()._read_report(size, timeout_ms)

    identity = _identity()
    info0 = replace(I2cInfo.from_report(identity, 0, i2c_info_report()), state=0)
    report1 = bytearray(i2c_info_report())
    report1[0] = 0x22
    info1 = replace(I2cInfo.from_report(identity, 1, bytes(report1)), state=0)
    adapter = FailedReadAdapter(info0)
    adapter.i2c_infos[1] = info1
    channels = [HidI2cChannel(adapter, info) for info in (info0, info1)]
    errors = []

    def transfer(channel):
        try:
            channel.transfer(0x50, b"\x10", 0)
        except CompletionUnknownError as exc:
            errors.append(exc)

    threads = [Thread(target=transfer, args=(channel,)) for channel in channels]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=3)
    assert all(not thread.is_alive() for thread in threads)
    assert len(errors) == 2
    assert all(error.affected_report_ids == (0x21, 0x23) for error in errors)
    assert adapter.commands == [0x20, 0x20]
    adapter.responses.clear()
    for channel in channels:
        assert channel.transfer(0x50, b"\x20", 0) == b""
    assert adapter.commands == [0x20] * 4


def test_new_channel_after_interface_failure_checks_status_before_first_use():
    class ShortOnceAdapter(ReportAdapter):
        def _write_report(self, report):
            written = super()._write_report(report)
            return written - 1 if len(self.commands) == 1 else written

    identity = _identity()
    info0 = replace(I2cInfo.from_report(identity, 0, i2c_info_report()), state=0)
    report1 = bytearray(i2c_info_report())
    report1[0] = 0x22
    info1 = replace(I2cInfo.from_report(identity, 1, bytes(report1)), state=0)
    adapter = ShortOnceAdapter(i2c_info=info0)
    adapter.i2c_infos[1] = info1
    channel0 = HidI2cChannel(adapter, info0)
    with pytest.raises(CompletionUnknownError):
        channel0.transfer(0x50, b"\x10", 0)
    adapter.responses.clear()
    channel1 = HidI2cChannel(adapter, info1)
    assert channel1.transfer(0x50, b"\x20", 0) == b""
    assert adapter.feature_reads == [0x20, 0x22]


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
    assert not adapter._channels._session_failed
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
    adapter.i2c_infos[0] = replace(info, state=0)
    channel = HidI2cChannel(adapter, adapter.i2c_infos[0])
    adapter.channel_dispatcher = adapter._channels

    assert channel.transfer(0x50, b"\x10", 0) == b""
    assert not adapter._channels._session_failed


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
    adapter.i2c_infos[0] = replace(info0, state=0)
    adapter.i2c_infos[1] = info1
    adapter.i2c_infos[1] = replace(info1, state=0)
    channels = {
        channel: HidI2cChannel(adapter, adapter.i2c_infos[channel])
        for channel in (0, 1)
    }
    results = {}
    failures = []

    def transfer(channel_id):
        try:
            results[channel_id] = channels[channel_id].transfer(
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
    assert not adapter._channels._session_failed
