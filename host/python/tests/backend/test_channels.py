# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Concurrent live-channel behavior with a report-level fake HID endpoint."""

from asyncio import CancelledError as AsyncCancelledError
from concurrent.futures import CancelledError
from dataclasses import replace
from threading import Event, Thread, current_thread

import pytest

from openhidbus._hid_io import NativeWorkerBusyError
from openhidbus.backend import HidApiBackend
from openhidbus.errors import (
    CompletionUnknownError,
    DeviceError,
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
)
from openhidbus.i2c import SMBus
from openhidbus.ohbp.codec import StreamHeader, fragment_message
from openhidbus.ohbp.i2c_commands import I2cClock, I2cTransfer
from openhidbus.ohbp.i2c_host_channel import HidI2cChannel
from openhidbus.ohbp.i2c_info import I2cInfo
from openhidbus.ohbp.spi_channel import SpiSettings
from openhidbus.ohbp.spi_commands import SpiClock
from openhidbus.ohbp.spi_host_channel import HidSpiChannel
from openhidbus.ohbp.spi_info import SpiInfo
from openhidbus.spi import SpiDev
from tests.backend.channel_fakes import ReportAdapter, _identity
from tests.fixtures import (
    i2c_info_report,
    identity_report,
    spi_info_report,
)


@pytest.mark.parametrize("bus", ["i2c", "spi"])
def test_native_channel_read_info_retains_observed_inhibition(bus):
    if bus == "i2c":
        info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
        adapter = ReportAdapter(i2c_info=info)
        channel = HidI2cChannel(adapter, info, rate_hz=100_000)
        infos = adapter.i2c_infos

        def invoke():
            return channel.set_clock(100_000)
    else:
        info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
        adapter = ReportAdapter(spi_info=info)
        channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
        infos = adapter.spi_infos

        def invoke():
            return channel.set_clock(1_000_000)

    infos[0] = replace(info, state=1)
    assert channel.read_info().state == 1
    infos[0] = info
    assert channel.read_info().state == 3
    with pytest.raises(TransportError, match="recovery is unresolved"):
        invoke()
    assert adapter.commands == []


@pytest.mark.parametrize("bus", ["i2c", "spi"])
def test_native_channel_read_info_invalidates_confirmed_clock_on_drift(bus):
    if bus == "i2c":
        info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
        adapter = ReportAdapter(i2c_info=info)
        channel = HidI2cChannel(adapter, info, rate_hz=100_000)
        channel.set_clock(100_000)
        adapter.i2c_infos[0] = replace(adapter.i2c_infos[0], clock_hz=200_000)
        assert channel.read_info().clock_hz == 200_000
        channel.transfer(0x50, b"\x10", 0)
        assert adapter.commands == [0x21, 0x21, 0x20]
    else:
        info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
        adapter = ReportAdapter(spi_info=info)
        channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
        channel.set_config(SpiSettings(0))
        channel.set_clock(1_000_000)
        adapter.spi_infos[0] = replace(adapter.spi_infos[0], clock_hz=500_000)
        assert channel.read_info().clock_hz == 500_000
        channel.exchange(0, 0, False, False, 1_000_000, b"\x9f", 1)
        assert adapter.commands == [0x43, 0x41, 0x41, 0x40]


@pytest.mark.parametrize("bus", ["i2c", "spi"])
def test_native_channel_read_info_does_not_clear_pending_control_check(bus):
    class FailedInfoAdapter(ReportAdapter):
        fail_info = True

        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.checks_at_write = []

        def feature_report(self, report_id):
            if self.fail_info and self.commands:
                raise OSError("INFO unavailable")
            return super().feature_report(report_id)

        def _write_report(self, report):
            self.checks_at_write.append(
                (StreamHeader.decode(report[4 : 4 + report[3]]).cmd, len(self.feature_reads))
            )
            return super()._write_report(report)

    if bus == "i2c":
        info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
        adapter = FailedInfoAdapter(i2c_info=info)
        channel = HidI2cChannel(adapter, info, rate_hz=100_000)

        def invoke():
            return channel.set_clock(100_000)

        def finish():
            return channel.transfer(0x50, b"\x10", 0)

        clock_command = 0x21
    else:
        info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
        adapter = FailedInfoAdapter(spi_info=info)
        channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)

        def invoke():
            return channel.set_clock(1_000_000)

        def finish():
            return channel.exchange(
                0, 0, False, False, 1_000_000, b"\x9f", 1, settings=SpiSettings(0)
            )

        clock_command = 0x41

    with pytest.raises(OSError, match="INFO unavailable"):
        invoke()
    adapter.fail_info = False
    assert channel.read_info().state == 0
    finish()
    clock_checks = [count for command, count in adapter.checks_at_write if command == clock_command]
    assert len(clock_checks) == 2
    assert clock_checks[1] >= 3


@pytest.mark.parametrize("bus", ["i2c", "spi"])
def test_native_channel_read_info_fails_session_on_identity_change(bus):
    class ChangedSessionAdapter(ReportAdapter):
        def feature_report(self, report_id):
            report = bytearray(super().feature_report(report_id))
            report[4:6] = (self.identity.session_id + 1).to_bytes(2, "little")
            return bytes(report)

    if bus == "i2c":
        info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
        adapter = ChangedSessionAdapter(i2c_info=info)
        channel = HidI2cChannel(adapter, info, rate_hz=100_000)
    else:
        info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
        adapter = ChangedSessionAdapter(spi_info=info)
        channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    with pytest.raises(SessionMismatchError):
        channel.read_info()
    assert adapter._channels._session_failed
    assert adapter.commands == []


@pytest.mark.parametrize("bus", ["i2c", "spi"])
@pytest.mark.parametrize("interrupted", [False, True])
@pytest.mark.parametrize("status", [0x0A, 0x15])
def test_inhibited_or_internal_status_blocks_reuse_even_if_info_reports_ready(
    bus, interrupted, status
):
    class InternalAdapter(ReportAdapter):
        did_interrupt = False

        def _write_report(self, report):
            written = super()._write_report(report)
            request = StreamHeader.decode(report[4 : 4 + report[3]])
            if request.cmd in (0x20, 0x40):
                self.responses.clear()
                response = StreamHeader(
                    request.seq, request.cmd, status, 0, 0, request.target
                ).encode()
                self.responses.extend(fragment_message(report[0], response, 64))
            return written

        def _read_report(self, size, timeout_ms):
            if interrupted and not self.did_interrupt and self.commands[-1] in (0x20, 0x40):
                self.did_interrupt = True
                raise KeyboardInterrupt()
            return super()._read_report(size, timeout_ms)

    if bus == "i2c":
        info = replace(I2cInfo.from_report(_identity(), 0, i2c_info_report()), state=0)
        adapter = InternalAdapter(i2c_info=info)
        channel, _ = _prepared_i2c_channel(adapter)

        def invoke():
            return channel.transfer(0x50, b"\x10", 0)
    else:
        info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
        adapter = InternalAdapter(spi_info=info)
        channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)

        def invoke():
            return channel.exchange(
                0, 0, False, False, 1_000_000, b"\x10", 0, settings=SpiSettings(0)
            )

    if interrupted:
        with pytest.raises(KeyboardInterrupt) as caught:
            invoke()
        assert caught.value.request_result.status == status
    else:
        with pytest.raises(DeviceError) as caught:
            invoke()
        assert caught.value.status == status
    before = len(adapter.commands)
    with pytest.raises(UnsupportedOperationError, match="recovery"):
        invoke()
    with pytest.raises(UnsupportedOperationError, match="recovery"):
        channel._transport.exchange(lambda _: None)
    assert len(adapter.commands) == before


def _prepared_i2c_channel(adapter):
    adapter.i2c_infos[0] = replace(adapter.i2c_infos[0], state=0)
    channel = HidI2cChannel(adapter, adapter.i2c_infos[0], rate_hz=100_000)
    channel._state.clock_confirmed = True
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
    with pytest.raises(TransportError, match="delivery"):
        channel.transfer(0x50, b"\x10", 0)
    assert adapter.commands == [0x20]


def test_deadline_clock_failure_before_output_reports_unsubmitted_request():
    class ClockFailureAdapter(ReportAdapter):
        def __init__(self, i2c_info):
            super().__init__(i2c_info=i2c_info)
            self.clock_fails = True

        def _boottime(self):
            if self.clock_fails:
                raise UnsupportedOperationError("clock unavailable")
            return 0.0

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ClockFailureAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)

    with pytest.raises(UnsupportedOperationError, match="clock unavailable") as caught:
        channel.transfer(0x50, b"\x10", 0)
    assert caught.value.request_not_submitted
    assert adapter.commands == []
    adapter.clock_fails = False
    channel.transfer(0x50, b"\x10", 0)
    assert adapter.commands == [0x20]


@pytest.mark.parametrize(
    ("failure", "attempts"),
    [
        (UnsupportedOperationError, 65534),
        (KeyboardInterrupt, 1),
    ],
)
def test_unsubmitted_requests_do_not_reuse_last_answered_sequence(failure, attempts):
    class ClockFailureAdapter(ReportAdapter):
        def __init__(self, i2c_info):
            super().__init__(i2c_info=i2c_info)
            self.failure = None
            self.sequences = []

        def _boottime(self):
            if self.failure is not None:
                raise self.failure("clock unavailable")
            return 0.0

        def _write_report(self, report):
            self.sequences.append(StreamHeader.decode(report[4 : 4 + report[3]]).seq)
            return super()._write_report(report)

    info = replace(I2cInfo.from_report(_identity(), 0, i2c_info_report()), state=0)
    adapter = ClockFailureAdapter(i2c_info=info)
    channel = HidI2cChannel(adapter, info, rate_hz=None)
    channel.transfer(0x50, b"\x10", 0)
    adapter.failure = failure
    for _ in range(attempts):
        with pytest.raises(failure) as caught:
            channel.transfer(0x50, b"\x10", 0)
        assert caught.value.request_not_submitted
    adapter.failure = None
    channel.transfer(0x50, b"\x10", 0)
    assert adapter.sequences == [1, 2]


def test_pre_output_clock_failure_does_not_fail_another_pending_channel():
    class ConcurrentAdapter(ReportAdapter):
        def __init__(self, i2c_info, spi_info):
            super().__init__(i2c_info=i2c_info, spi_info=spi_info)
            self.read_started = Event()
            self.release_read = Event()

        def _boottime(self):
            if current_thread().name == "clock-failing-caller":
                raise UnsupportedOperationError("clock unavailable")
            return 0.0

        def _read_report(self, size, timeout_ms):
            self.read_started.set()
            assert self.release_read.wait(timeout=2)
            return super()._read_report(size, timeout_ms)

    i2c_info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    spi_info = SpiInfo.from_report(_identity(), 0, spi_info_report())
    adapter = ConcurrentAdapter(i2c_info, spi_info)
    i2c, _ = _prepared_i2c_channel(adapter)
    spi = adapter.channel(0x41, 64, 100)
    results = []
    failures = []

    def spi_work():
        try:
            results.append(
                spi.exchange(lambda seq: SpiClock(seq, 1_000_000, 250_000, 1_000_000, 1_000_000))
            )
        except Exception as exc:
            failures.append(exc)

    def failing_work():
        try:
            i2c.transfer(0x50, b"\x10", 0)
        except Exception as exc:
            failures.append(exc)

    spi_worker = Thread(target=spi_work)
    failed_worker = Thread(target=failing_work, name="clock-failing-caller")
    spi_worker.start()
    try:
        assert adapter.read_started.wait(timeout=2)
        failed_worker.start()
        failed_worker.join(timeout=2)
        assert not failed_worker.is_alive()
    finally:
        adapter.release_read.set()
        spi_worker.join(timeout=2)
    assert not spi_worker.is_alive()
    assert len(failures) == 1
    assert isinstance(failures[0], UnsupportedOperationError)
    assert failures[0].request_not_submitted
    assert results == [(0, 1_000_000)]
    assert adapter.commands == [0x41]


def test_deadline_clock_failure_does_not_clear_earlier_unattributed_input():
    class StaleInputAdapter(ReportAdapter):
        def _boottime(self):
            self._channels._dispatch_input(bytes([0x21]) + bytes(63))
            raise UnsupportedOperationError("clock unavailable")

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = StaleInputAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)

    with pytest.raises(CompletionUnknownError):
        channel.transfer(0x50, b"\x10", 0)
    assert adapter.commands == []
    with pytest.raises(TransportError, match="delivery"):
        channel.transfer(0x50, b"\x10", 0)


def test_deadline_clock_failure_after_output_reports_unknown_completion():
    class ClockFailureAdapter(ReportAdapter):
        def __init__(self, i2c_info):
            super().__init__(i2c_info=i2c_info)
            self.clock_calls = 0

        def _boottime(self):
            self.clock_calls += 1
            if self.clock_calls > 1:
                raise UnsupportedOperationError("clock unavailable")
            return 0.0

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ClockFailureAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)

    with pytest.raises(CompletionUnknownError):
        channel.transfer(0x50, b"\x10", 0)
    assert adapter.commands == [0x20]
    with pytest.raises(TransportError, match="delivery"):
        channel.transfer(0x50, b"\x10", 0)
    assert adapter.commands == [0x20]


def test_write_timeout_tracks_provisional_response_to_original_deadline():
    class TimedOutWriteAdapter(ReportAdapter):
        clock_calls = 0

        def _write_report(self, report):
            super()._write_report(report)
            raise TimeoutError("write outcome unavailable")

        def _boottime(self):
            self.clock_calls += 1
            return 100.0 if self.clock_calls >= 5 else 0.0

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = TimedOutWriteAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)
    with pytest.raises(CompletionUnknownError) as caught:
        channel.transfer(0x50, b"\x10", 0)
    assert isinstance(caught.value.__cause__, TimeoutError)
    waiter = adapter._channels._unresolved_waiters[0x21]
    assert waiter.provisional and waiter.result is not None
    assert not adapter._channels._session_failed
    assert adapter.commands == [0x20]
    with pytest.raises(TransportError, match="delivery is unresolved"):
        channel.transfer(0x50, b"\x20", 0)


def test_interruption_during_write_reconciliation_preserves_both_failures():
    class InterruptedReconciliationAdapter(ReportAdapter):
        clock_calls = 0
        interrupted = False

        def _write_report(self, report):
            super()._write_report(report)
            raise TimeoutError("write outcome unavailable")

        def _read_report(self, size, timeout_ms):
            if not self.interrupted:
                self.interrupted = True
                raise KeyboardInterrupt()
            return super()._read_report(size, timeout_ms)

        def _boottime(self):
            self.clock_calls += 1
            return 100.0 if self.clock_calls >= 6 else 0.0

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = InterruptedReconciliationAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)
    with pytest.raises(KeyboardInterrupt) as caught:
        channel.transfer(0x50, b"\x10", 0)
    assert isinstance(caught.value.write_error, TimeoutError)
    assert isinstance(caught.value.completion_error, CompletionUnknownError)
    assert not hasattr(caught.value, "request_result")
    assert adapter._channels._unresolved_waiters[0x21].provisional
    assert adapter.commands == [0x20]


def test_uncertain_write_does_not_stop_independent_channel():
    class ConcurrentAdapter(ReportAdapter):
        i2c_clock_calls = 0

        def __init__(self, i2c_info, spi_info):
            super().__init__(i2c_info=i2c_info, spi_info=spi_info)
            self.paused = Event()
            self.release = Event()

        def _write_report(self, report):
            result = super()._write_report(report)
            if report[0] == 0x21:
                raise TimeoutError("write outcome unavailable")
            return result

        def _boottime(self):
            if current_thread().name == "uncertain-writer":
                self.i2c_clock_calls += 1
                if self.i2c_clock_calls == 5:
                    self.paused.set()
                    assert self.release.wait(timeout=2)
                    return 100.0
            return 0.0

    i2c_info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    spi_info = SpiInfo.from_report(_identity(), 0, spi_info_report())
    adapter = ConcurrentAdapter(i2c_info, spi_info)
    i2c, _ = _prepared_i2c_channel(adapter)
    spi = adapter.channel(0x41, 64, 100)
    failures = []

    def i2c_work():
        try:
            i2c.transfer(0x50, b"\x10", 0)
        except CompletionUnknownError as exc:
            failures.append(exc)

    worker = Thread(target=i2c_work, name="uncertain-writer")
    worker.start()
    try:
        assert adapter.paused.wait(timeout=2)
        result = spi.exchange(lambda seq: SpiClock(seq, 1_000_000, 250_000, 1_000_000, 1_000_000))
        assert result == (0, 1_000_000)
        assert not adapter._channels._session_failed
    finally:
        adapter.release.set()
        worker.join(timeout=2)
    assert not worker.is_alive()
    assert len(failures) == 1
    assert adapter.commands == [0x20, 0x41]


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
        def __init__(self, i2c_info):
            super().__init__(i2c_info=i2c_info)
            self.sequences = []

        def _write_report(self, report):
            self.sequences.append(StreamHeader.decode(report[4 : 4 + report[3]]).seq)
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
    assert adapter.sequences == [1, 2]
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
    first = HidI2cChannel(adapter, info, rate_hz=100_000)
    second = HidI2cChannel(adapter, info, rate_hz=100_000)
    first._state.clock_confirmed = True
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
                request = StreamHeader.decode(report[4 : 4 + report[3]])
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

        def diagnostic_feature_report(self, _report_id):
            raise NativeWorkerBusyError(
                "diagnostic INFO was not attempted because native HID access is busy"
            )

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = StatusFailureAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)
    with SMBus(channel) as bus:
        with pytest.raises(CompletionUnknownError) as caught:
            bus.write_byte(0x50, 0x10)
        assert isinstance(caught.value.cleanup_errors[0], NativeWorkerBusyError)
        assert "not attempted" in str(caught.value.cleanup_errors[0])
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
    channels = [HidI2cChannel(adapter, info, rate_hz=100_000) for info in (info0, info1)]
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
    info = replace(info, settings=0, capabilities=replace(info.capabilities, cs_high=0))
    adapter = MalformedOnceAdapter(spi_info=info)
    with SpiDev(HidSpiChannel(adapter, info, 0, no_external_selects=True), 0) as spi:
        spi.max_speed_hz = 1_000_000
        with pytest.raises(CompletionUnknownError) as caught:
            spi.xfer([0x9F])
        assert caught.value.channel_info.state == 0
        assert adapter.commands.count(0x40) == 1
        assert spi.xfer([0x00]) == [0xA5]
    assert adapter.commands.count(0x40) == 2


@pytest.mark.parametrize("command", [0x43, 0x41])
def test_uncertain_spi_preparation_blocks_reuse_without_replay(command):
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
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    with pytest.raises(CompletionUnknownError):
        channel.exchange(0, 0, False, False, 1_000_000, b"\x9f", 1, settings=SpiSettings(0))
    assert adapter.commands.count(command) == 1
    with pytest.raises(UnsupportedOperationError, match="outcome is unknown"):
        channel.exchange(0, 0, False, False, 1_000_000, b"\x00", 1, settings=SpiSettings(0))
    assert adapter.commands.count(command) == 1


def test_uncertain_i2c_clock_blocks_reuse_without_replay():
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
    with SMBus(HidI2cChannel(adapter, info, rate_hz=100_000)) as bus:
        with pytest.raises(CompletionUnknownError):
            bus.write_byte(0x50, 0x10)
        assert adapter.commands == [0x21]
        with pytest.raises(UnsupportedOperationError, match="clock outcome is unknown"):
            bus.write_byte(0x50, 0x20)
    assert adapter.commands == [0x21]


@pytest.mark.parametrize("command", [0x21, 0x41, 0x43])
def test_failed_preparation_with_unknown_outcome_blocks_reuse(command):
    class FailedPreparationAdapter(ReportAdapter):
        def _write_report(self, report):
            written = super()._write_report(report)
            if self.commands[-1] == command:
                request = StreamHeader.decode(report[4 : 4 + report[3]])
                response = StreamHeader(request.seq, command, 0x15, 0, 0, 0).encode()
                self.responses.clear()
                self.responses.extend(fragment_message(report[0], response, 64))
            return written

    if command == 0x21:
        info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
        adapter = FailedPreparationAdapter(i2c_info=info)
        channel = HidI2cChannel(adapter, info, rate_hz=100_000)

        def invoke():
            return channel.transfer(0x50, b"\x10", 0)
    else:
        info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
        adapter = FailedPreparationAdapter(spi_info=info)
        channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)

        def invoke():
            return channel.exchange(
                0, 0, False, False, 1_000_000, b"\x9f", 1, settings=SpiSettings(0)
            )

    with pytest.raises(DeviceError) as caught:
        invoke()
    assert caught.value.status == 0x15
    with pytest.raises(UnsupportedOperationError, match="outcome is unknown"):
        invoke()
    assert adapter.commands.count(command) == 1
    assert 0x20 not in adapter.commands and 0x40 not in adapter.commands


@pytest.mark.parametrize("command", [0x21, 0x41, 0x43])
@pytest.mark.parametrize("status", [0x13, 0x14])
@pytest.mark.parametrize("interrupted", [False, True])
@pytest.mark.parametrize("drift", [False, True])
def test_execution_failure_allows_later_call_only_after_retained_info(
    command, status, interrupted, drift
):
    class FailedControlAdapter(ReportAdapter):
        interrupt_pending = interrupted

        def _write_report(self, report):
            request = StreamHeader.decode(report[4 : 4 + report[3]])
            if request.cmd == command and command not in self.commands:
                self.commands.append(command)
                response = StreamHeader(request.seq, command, status, 0, 0, 0).encode()
                self.responses.extend(fragment_message(report[0], response, 64))
                return len(report)
            return super()._write_report(report)

        def _read_report(self, size, timeout_ms):
            if self.interrupt_pending:
                self.interrupt_pending = False
                raise KeyboardInterrupt()
            return super()._read_report(size, timeout_ms)

    if command == 0x21:
        info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
        adapter = FailedControlAdapter(i2c_info=info)
        channel = HidI2cChannel(adapter, info, rate_hz=None)
        infos = adapter.i2c_infos

        def invoke():
            return channel.set_clock(100_000)
    else:
        info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
        adapter = FailedControlAdapter(spi_info=info)
        channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
        infos = adapter.spi_infos

        def invoke():
            if command == 0x41:
                return channel.set_clock(1_000_000)
            return channel.set_config(SpiSettings(0))

    with pytest.raises(KeyboardInterrupt if interrupted else DeviceError) as caught:
        invoke()
    if interrupted:
        assert caught.value.request_result == (status if command == 0x43 else (status, None))
    else:
        assert caught.value.status == status
    assert adapter.commands == [command]
    if drift:
        infos[0] = replace(info, clock_hz=info.clock_hz + 1)
        with pytest.raises(UnsupportedOperationError):
            invoke()
        assert adapter.commands == [command]
        infos[0] = info
    invoke()
    assert adapter.commands == [command, command]


@pytest.mark.parametrize("command", [0x21, 0x41, 0x43])
def test_execution_failure_inhibited_info_blocks_later_call(command):
    class InhibitedAdapter(ReportAdapter):
        def _write_report(self, report):
            request = StreamHeader.decode(report[4 : 4 + report[3]])
            self.commands.append(request.cmd)
            response = StreamHeader(request.seq, command, 0x13, 0, 0, 0).encode()
            self.responses.extend(fragment_message(report[0], response, 64))
            infos = self.i2c_infos if command == 0x21 else self.spi_infos
            infos[0] = replace(infos[0], state=1)
            return len(report)

    if command == 0x21:
        info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
        adapter = InhibitedAdapter(i2c_info=info)
        channel = HidI2cChannel(adapter, info, rate_hz=None)

        def invoke():
            return channel.set_clock(100_000)
    else:
        info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
        adapter = InhibitedAdapter(spi_info=info)
        channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)

        def invoke():
            if command == 0x41:
                return channel.set_clock(1_000_000)
            return channel.set_config(SpiSettings(0))

    with pytest.raises(DeviceError):
        invoke()
    with pytest.raises((UnsupportedOperationError, TransportError)):
        invoke()
    assert adapter.commands == [command]


@pytest.mark.parametrize("command", [0x21, 0x41, 0x43])
def test_execution_failure_does_not_repeat_control_for_later_current_settings(command):
    class FailedControlAdapter(ReportAdapter):
        def _write_report(self, report):
            request = StreamHeader.decode(report[4 : 4 + report[3]])
            if request.cmd == command and command not in self.commands:
                self.commands.append(command)
                response = StreamHeader(request.seq, command, 0x14, 0, 0, 0).encode()
                self.responses.extend(fragment_message(report[0], response, 64))
                return len(report)
            return super()._write_report(report)

    if command == 0x21:
        info = replace(I2cInfo.from_report(_identity(), 0, i2c_info_report()), state=0)
        adapter = FailedControlAdapter(i2c_info=info)
        channel = HidI2cChannel(adapter, info, rate_hz=None)
        with pytest.raises(DeviceError):
            channel.set_clock(400_000)
        channel.transfer(0x50, b"\x10", 0)
        assert adapter.commands == [0x21, 0x20]
    else:
        info = SpiInfo.from_report(_identity(), 0, spi_info_report())
        info = replace(
            info, state=0, settings=0, capabilities=replace(info.capabilities, cs_high=0)
        )
        adapter = FailedControlAdapter(spi_info=info)
        channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
        with pytest.raises(DeviceError):
            if command == 0x41:
                channel.set_clock(500_000)
            else:
                channel.set_config(SpiSettings(0, three_wire=True))
        channel.exchange(0, 0, False, False, None, b"\x9f", 1)
        assert adapter.commands == [command, 0x40]


@pytest.mark.parametrize("command", [0x41, 0x43])
def test_spi_control_failure_requires_previous_configuration(command):
    class FailedControlAdapter(ReportAdapter):
        def _write_report(self, report):
            request = StreamHeader.decode(report[4 : 4 + report[3]])
            if request.cmd == command and command not in self.commands:
                self.commands.append(command)
                response = StreamHeader(request.seq, command, 0x13, 0, 0, 0).encode()
                self.responses.extend(fragment_message(report[0], response, 64))
                return len(report)
            return super()._write_report(report)

    info = SpiInfo.from_report(_identity(), 0, spi_info_report())
    info = replace(info, state=0, settings=0, capabilities=replace(info.capabilities, cs_high=0))
    adapter = FailedControlAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    with pytest.raises(DeviceError):
        if command == 0x41:
            channel.set_clock(500_000)
        else:
            channel.set_config(SpiSettings(0, three_wire=True))
    adapter.spi_infos[0] = replace(info, settings=2)
    with pytest.raises(UnsupportedOperationError, match="previous settings"):
        channel.exchange(0, 0, False, False, None, b"\x9f", 1)
    assert adapter.commands == [command]
    adapter.spi_infos[0] = info
    channel.exchange(0, 0, False, False, None, b"\x9f", 1)
    assert adapter.commands == [command, 0x40]


@pytest.mark.parametrize("bus", ["i2c", "spi"])
def test_control_failure_requires_fresh_info_even_through_another_handle(bus):
    class FailedControlAdapter(ReportAdapter):
        fail_info = False

        def feature_report(self, report_id):
            if self.fail_info:
                raise TransportError("INFO unavailable")
            return super().feature_report(report_id)

        def _write_report(self, report):
            request = StreamHeader.decode(report[4 : 4 + report[3]])
            if not self.commands:
                self.commands.append(request.cmd)
                self.fail_info = True
                response = StreamHeader(request.seq, request.cmd, 0x13, 0, 0, 0).encode()
                self.responses.extend(fragment_message(report[0], response, 64))
                return len(report)
            return super()._write_report(report)

    if bus == "i2c":
        info = replace(I2cInfo.from_report(_identity(), 0, i2c_info_report()), state=0)
        adapter = FailedControlAdapter(i2c_info=info)
        first = HidI2cChannel(adapter, info, rate_hz=None)
        other = HidI2cChannel(adapter, info, rate_hz=None)
        with pytest.raises(DeviceError):
            first.set_clock(400_000)

        def invoke():
            return other.transfer(0x50, b"\x10", 0)

        expected = [0x21, 0x20]
    else:
        info = SpiInfo.from_report(_identity(), 0, spi_info_report())
        info = replace(
            info, state=0, settings=0, capabilities=replace(info.capabilities, cs_high=0)
        )
        adapter = FailedControlAdapter(spi_info=info)
        first = HidSpiChannel(adapter, info, 0, no_external_selects=True)
        other = HidSpiChannel(adapter, info, 0, no_external_selects=True)
        with pytest.raises(DeviceError):
            first.set_config(SpiSettings(0, three_wire=True))

        def invoke():
            return other.exchange(0, 0, False, False, None, b"\x9f", 1)

        expected = [0x43, 0x40]
    with pytest.raises(TransportError, match="INFO unavailable"):
        invoke()
    assert adapter.commands == expected[:1]
    adapter.fail_info = False
    invoke()
    assert adapter.commands == expected


@pytest.mark.parametrize("bus", ["i2c", "spi"])
@pytest.mark.parametrize("prepared", [False, True])
@pytest.mark.parametrize("failure", ["device", "interrupted", "wrapped"])
def test_facade_retains_only_actually_confirmed_clock_on_later_failure(  # noqa: C901 - parametrized failure matrix
    bus, prepared, failure, monkeypatch
):
    class FailedTransferAdapter(ReportAdapter):
        interrupt_pending = failure == "interrupted"
        fail_info = False

        def _write_report(self, report):
            request = StreamHeader.decode(report[4 : 4 + report[3]])
            if request.cmd in (0x20, 0x40):
                self.commands.append(request.cmd)
                self.fail_info = True
                response = StreamHeader(
                    request.seq, request.cmd, 0x09, 0, 0, request.target
                ).encode()
                self.responses.extend(fragment_message(report[0], response, 64))
                return len(report)
            return super()._write_report(report)

        def _read_report(self, size, timeout_ms):
            if self.fail_info and self.interrupt_pending:
                self.interrupt_pending = False
                raise KeyboardInterrupt()
            return super()._read_report(size, timeout_ms)

        def feature_report(self, report_id):
            if self.fail_info:
                raise TransportError("status unavailable")
            return super().feature_report(report_id)

    if bus == "i2c":
        info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
        info = replace(info, state=3 if prepared else 0)
        adapter = FailedTransferAdapter(i2c_info=info)
        channel = HidI2cChannel(adapter, info, rate_hz=400_000 if prepared else None)
        facade = SMBus(channel)

        def invoke():
            return facade.write_byte(0x50, 0x10)

        rate = 400_000
    else:
        info = SpiInfo.from_report(_identity(), 0, spi_info_report())
        info = replace(
            info,
            state=3 if prepared else 0,
            settings=0,
            capabilities=replace(info.capabilities, cs_high=0),
        )
        adapter = FailedTransferAdapter(spi_info=info)
        channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
        facade = SpiDev(channel, 0)
        if prepared:
            facade.max_speed_hz = 500_000

        def invoke():
            return facade.xfer([0x9F])

        rate = 500_000

    if failure == "wrapped":
        original_exchange = channel._transport.exchange

        def fail_transfer(make_request, **kwargs):
            if StreamHeader.decode(make_request(1).encode()).cmd in (0x20, 0x40):
                adapter.fail_info = True
                raise OSError("transfer unavailable")
            return original_exchange(make_request, **kwargs)

        monkeypatch.setattr(channel._transport, "exchange", fail_transfer)

    expected_error = {
        "device": DeviceError,
        "interrupted": KeyboardInterrupt,
        "wrapped": CompletionUnknownError,
    }[failure]
    with pytest.raises(expected_error) as caught:
        invoke()
    result = getattr(caught.value, "confirmed_clock_result", None)
    if prepared:
        assert result.accepted_rate_hz == rate
        assert result.info.clock_hz == rate
        assert result.info.state == 0
    else:
        assert result is None
    assert caught.value.cleanup_errors
    if failure == "interrupted":
        assert caught.value.request_result.status == 0x09
    else:
        assert caught.value.control_result is None


def test_spi_failure_retains_both_confirmed_preparations():
    class FailedTransferAdapter(ReportAdapter):
        def _write_report(self, report):
            request = StreamHeader.decode(report[4 : 4 + report[3]])
            if request.cmd == 0x40:
                self.commands.append(request.cmd)
                response = StreamHeader(
                    request.seq, request.cmd, 0x09, 0, 0, request.target
                ).encode()
                self.responses.extend(fragment_message(report[0], response, 64))
                return len(report)
            return super()._write_report(report)

    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = FailedTransferAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    settings = SpiSettings(0)
    with pytest.raises(DeviceError) as caught:
        channel.exchange(0, 0, False, False, 500_000, b"\x9f", 1, settings=settings)
    assert adapter.commands == [0x43, 0x41, 0x40]
    assert caught.value.spi_configuration_result.accepted_settings == settings
    assert caught.value.confirmed_clock_result.accepted_rate_hz == 500_000
    assert caught.value.confirmed_clock_result.info.settings == 0


def test_post_command_info_budget_starts_at_response_commit(monkeypatch):
    class DelayedVerificationAdapter(ReportAdapter):
        now = 0.0

        def _boottime(self):
            return self.now

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = DelayedVerificationAdapter(i2c_info=info)
    channel = HidI2cChannel(adapter, info, rate_hz=100_000)
    confirm_info = channel._transport.confirm_info

    def confirm_after_deadline(verify):
        adapter.now = 6.0
        confirm_info(verify)

    monkeypatch.setattr(channel._transport, "confirm_info", confirm_after_deadline)
    with pytest.raises(TransportError, match="verification deadline expired") as caught:
        channel.set_clock(100_000)

    assert caught.value.control_result == (0, 100_000)
    assert adapter.feature_reads == [0x20]  # Failure diagnostic, not verification.
    assert channel.transfer(0x50, b"\x10", 0) == b""
    assert adapter.commands == [0x21, 0x20]


@pytest.mark.parametrize(
    ("command", "control_result"),
    [
        (0x21, (0, 100_000)),
        (0x41, (0, 1_000_000)),
        (0x43, 0),
    ],
)
@pytest.mark.parametrize("late", [False, True])
def test_failed_info_check_preserves_successful_control_result(command, control_result, late):
    class FailedInfoAdapter(ReportAdapter):
        fail_info = True
        now = 0.0

        def _boottime(self):
            return self.now

        def feature_report(self, report_id):
            if self.fail_info and self.commands and self.commands[-1] == command:
                if late:
                    self.now += 6.0
                else:
                    raise OSError("INFO unavailable")
            return super().feature_report(report_id)

    if command == 0x21:
        info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
        adapter = FailedInfoAdapter(i2c_info=info)
        i2c = HidI2cChannel(adapter, info, rate_hz=100_000)

        def invoke():
            return i2c.transfer(0x50, b"\x10", 0)
    else:
        spi_info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
        adapter = FailedInfoAdapter(spi_info=spi_info)
        spi = HidSpiChannel(adapter, spi_info, 0, no_external_selects=True)

        def invoke():
            return spi.exchange(0, 0, False, False, 1_000_000, b"\x9f", 1, settings=SpiSettings(0))

    info_error = TransportError if late else OSError
    pattern = "verification deadline expired" if late else "INFO unavailable"
    with pytest.raises(info_error, match=pattern) as caught:
        invoke()
    assert caught.value.control_result == control_result
    assert 0x20 not in adapter.commands and 0x40 not in adapter.commands
    adapter.fail_info = False
    invoke()
    assert adapter.commands.count(command) == 1


@pytest.mark.parametrize(
    ("command", "control_result"),
    [
        (0x21, (0, 100_000)),
        (0x41, (0, 1_000_000)),
        (0x43, 0),
    ],
)
def test_facade_retains_control_result_when_info_check_fails(command, control_result):
    class FailedInfoAdapter(ReportAdapter):
        def feature_report(self, report_id):
            if self.commands and self.commands[-1] == command:
                raise TransportError("INFO unavailable")
            return super().feature_report(report_id)

    if command == 0x21:
        info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
        adapter = FailedInfoAdapter(i2c_info=info)
        bus = SMBus(HidI2cChannel(adapter, info, rate_hz=100_000))

        def invoke():
            return bus.read_byte(0x50)
    else:
        info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
        if command == 0x41:
            info = replace(info, settings=0, capabilities=replace(info.capabilities, cs_high=0))
        adapter = FailedInfoAdapter(spi_info=info)

        class ConfiguringSpiChannel(HidSpiChannel):
            def exchange(self, *args, **kwargs):
                if command == 0x43:
                    kwargs["settings"] = SpiSettings(0)
                return super().exchange(*args, **kwargs)

        spi = SpiDev(ConfiguringSpiChannel(adapter, info, 0, no_external_selects=True), 0)
        spi.max_speed_hz = 1_000_000

        def invoke():
            return spi.xfer([0x9F])

    with pytest.raises(CompletionUnknownError) as caught:
        invoke()
    assert caught.value.control_result == control_result
    assert caught.value.spi_configuration_result is None
    assert caught.value.bus_operation_not_submitted
    assert adapter.commands == [command]


@pytest.mark.parametrize("command", [0x21, 0x41, 0x43])
@pytest.mark.parametrize("status", [0x01, 0x05, 0x08, 0x09, 0x0A, 0x15])
def test_interrupted_rejected_control_preserves_outcome(command, status):
    class InterruptedRejectionAdapter(ReportAdapter):
        interrupted = False

        def _write_report(self, report):
            request = StreamHeader.decode(report[4 : 4 + report[3]])
            if request.cmd == command and not self.interrupted:
                self.commands.append(command)
                response = StreamHeader(request.seq, command, status, 0, 0, 0).encode()
                self.responses.extend(fragment_message(report[0], response, 64))
                return len(report)
            return super()._write_report(report)

        def _read_report(self, size, timeout_ms):
            if self.commands[-1] == command and not self.interrupted:
                self.interrupted = True
                raise KeyboardInterrupt()
            return super()._read_report(size, timeout_ms)

    if command == 0x21:
        info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
        adapter = InterruptedRejectionAdapter(i2c_info=info)
        channel = HidI2cChannel(adapter, info, rate_hz=None)

        def invoke():
            return channel.set_clock(100_000)
    else:
        info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
        adapter = InterruptedRejectionAdapter(spi_info=info)
        channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)

        def invoke():
            if command == 0x41:
                return channel.set_clock(1_000_000)
            return channel.set_config(SpiSettings(0))

    with pytest.raises(KeyboardInterrupt) as caught:
        invoke()
    assert caught.value.request_result == (status if command == 0x43 else (status, None))
    assert adapter.commands == [command]
    if status in (0x01, 0x05, 0x09):
        invoke()
        assert adapter.commands == [command, command]
    else:
        with pytest.raises(UnsupportedOperationError):
            invoke()
        assert adapter.commands == [command]


def test_interrupted_i2c_info_check_can_be_completed_on_next_call(monkeypatch):
    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ReportAdapter(i2c_info=info)
    channel = HidI2cChannel(adapter, info, rate_hz=100_000)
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


def test_interrupted_response_wait_blocks_replacement_request():
    class InterruptedAdapter(ReportAdapter):
        interrupted = False

        def _read_report(self, size, timeout_ms):
            self.interrupted = True
            raise KeyboardInterrupt()

        def _boottime(self):
            return 100.0 if self.interrupted else 0.0

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = InterruptedAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)
    with pytest.raises(KeyboardInterrupt) as caught:
        channel.transfer(0x50, b"\x10", 0)
    assert isinstance(caught.value.completion_error, CompletionUnknownError)
    with pytest.raises(TransportError, match="delivery is unresolved"):
        channel.transfer(0x50, b"\x20", 0)
    assert adapter.commands == [0x20]


@pytest.mark.parametrize("bus", ["i2c", "spi"])
def test_interruption_before_first_output_does_not_poison_channel(bus):
    class InterruptedBeforeOutput(ReportAdapter):
        interrupted = False

        def _boottime(self):
            if not self.interrupted:
                self.interrupted = True
                raise KeyboardInterrupt()
            return 0.0

    if bus == "i2c":
        info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
        adapter = InterruptedBeforeOutput(i2c_info=info)
        channel = HidI2cChannel(adapter, info, rate_hz=100_000)

        def invoke():
            return channel.transfer(0x50, b"\x10", 0)
    else:
        info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
        adapter = InterruptedBeforeOutput(spi_info=info)
        channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)

        def invoke():
            return channel.exchange(
                0, 0, False, False, 1_000_000, b"\x10", 0, settings=SpiSettings(0)
            )

    with pytest.raises(KeyboardInterrupt) as caught:
        invoke()
    assert caught.value.request_not_submitted is True
    assert adapter.commands == []
    invoke()
    assert adapter.commands[-1] == (0x20 if bus == "i2c" else 0x40)


@pytest.mark.parametrize("interruption", [KeyboardInterrupt, CancelledError, AsyncCancelledError])
def test_interrupted_response_wait_reconciles_committed_result(interruption):
    class InterruptedOnceAdapter(ReportAdapter):
        interrupted = False

        def _read_report(self, size, timeout_ms):
            if not self.interrupted:
                self.interrupted = True
                raise interruption()
            return super()._read_report(size, timeout_ms)

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = InterruptedOnceAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)
    with pytest.raises(interruption) as caught:
        channel.transfer(0x50, b"\x10", 2)
    result = caught.value.request_result
    assert (result.status, result.write_count, result.read_data) == (0, 1, b"\x00\x00")
    assert adapter.commands == [0x20]
    assert not adapter.responses


def test_interruption_after_native_read_retains_input_for_reconciliation():
    class InterruptedObservationAdapter(ReportAdapter):
        clock_calls = 0

        def _boottime(self):
            self.clock_calls += 1
            if self.clock_calls == 4:
                raise KeyboardInterrupt()
            return 0.0

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = InterruptedObservationAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)
    with pytest.raises(KeyboardInterrupt) as caught:
        channel.transfer(0x50, b"\x10", 2)
    result = caught.value.request_result
    assert (result.status, result.write_count, result.read_data) == (0, 1, b"\x00\x00")
    assert adapter.commands == [0x20]


def test_held_input_cannot_be_attributed_to_later_channel_handoff():  # noqa: C901 - threaded fake device
    class CrossChannelAdapter(ReportAdapter):
        i2c_clock_calls = 0
        used_stale = False

        def __init__(self, i2c_info, spi_info):
            super().__init__(i2c_info=i2c_info, spi_info=spi_info)
            self.paused = Event()
            self.release = Event()

        def _boottime(self):
            if current_thread().name == "interrupted-reader":
                self.i2c_clock_calls += 1
                if self.i2c_clock_calls == 4:
                    raise KeyboardInterrupt()
                if self.i2c_clock_calls == 5:
                    self.paused.set()
                    assert self.release.wait(timeout=2)
            return 0.0

        def _read_report(self, size, timeout_ms):
            if not self.used_stale:
                self.used_stale = True
                stale = StreamHeader(1, 0x41, 0, 0, 0, 0).encode()
                stale += (1_000_000).to_bytes(4, "little")
                return fragment_message(0x41, stale, 64)[0]
            return super()._read_report(size, timeout_ms)

    i2c_info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    spi_info = SpiInfo.from_report(_identity(), 0, spi_info_report())
    adapter = CrossChannelAdapter(i2c_info, spi_info)
    i2c, _ = _prepared_i2c_channel(adapter)
    spi = adapter.channel(0x41, 64, 100)
    interrupted = []
    spi_errors = []

    def i2c_work():
        try:
            i2c.transfer(0x50, b"\x10", 0)
        except KeyboardInterrupt as exc:
            interrupted.append(exc)

    def spi_work():
        try:
            spi.exchange(lambda seq: SpiClock(seq, 1_000_000, 250_000, 1_000_000, 1_000_000))
        except TransportError as exc:
            spi_errors.append(exc)

    first = Thread(target=i2c_work, name="interrupted-reader")
    second = Thread(target=spi_work)
    first.start()
    try:
        assert adapter.paused.wait(timeout=2)
        second.start()
        # The SPI END handoff waits until the held Input has been dispatched.
        second.join(timeout=0.1)
        assert second.is_alive()
        assert adapter.commands == [0x20]
    finally:
        adapter.release.set()
        first.join(timeout=2)
        if second.ident is not None:
            second.join(timeout=2)
    assert not first.is_alive()
    assert not second.is_alive()
    assert len(spi_errors) == 1
    assert len(interrupted) == 1 and hasattr(interrupted[0], "request_result")
    assert adapter.commands == [0x20]


def test_interrupted_request_retains_channel_gate_until_response():
    class DelayedAdapter(ReportAdapter):
        interrupted = False

        def __init__(self, info):
            super().__init__(i2c_info=info)
            self.waiting = Event()
            self.release = Event()

        def _read_report(self, size, timeout_ms):
            if not self.interrupted:
                self.interrupted = True
                raise KeyboardInterrupt()
            if not self.release.is_set():
                self.waiting.set()
                assert self.release.wait(timeout=2)
            return super()._read_report(size, timeout_ms)

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = DelayedAdapter(info)
    channel, _ = _prepared_i2c_channel(adapter)
    interrupted = []
    second_done = Event()
    errors = []

    def first():
        try:
            channel.transfer(0x50, b"\x10", 0)
        except KeyboardInterrupt as exc:
            interrupted.append(exc)

    def second():
        try:
            channel.transfer(0x50, b"\x20", 0)
        except Exception as exc:
            errors.append(exc)
        finally:
            second_done.set()

    first_thread = Thread(target=first)
    second_thread = Thread(target=second)
    first_thread.start()
    try:
        assert adapter.waiting.wait(timeout=2)
        second_thread.start()
        assert not second_done.wait(timeout=0.05)
        assert adapter.commands == [0x20]
    finally:
        adapter.release.set()
        first_thread.join(timeout=2)
        if second_thread.ident is not None:
            second_thread.join(timeout=2)
    assert not first_thread.is_alive() and not second_thread.is_alive()
    assert not errors
    assert len(interrupted) == 1 and hasattr(interrupted[0], "request_result")
    assert adapter.commands == [0x20, 0x20]


def test_session_close_during_interruption_reports_unknown_completion():
    class DelayedAdapter(ReportAdapter):
        interrupted = False

        def __init__(self, info):
            super().__init__(i2c_info=info)
            self.waiting = Event()
            self.release = Event()

        def _read_report(self, size, timeout_ms):
            if not self.interrupted:
                self.interrupted = True
                raise KeyboardInterrupt()
            self.waiting.set()
            assert self.release.wait(timeout=2)
            return super()._read_report(size, timeout_ms)

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = DelayedAdapter(info)
    channel, _ = _prepared_i2c_channel(adapter)
    interrupted = []

    def invoke():
        try:
            channel.transfer(0x50, b"\x10", 0)
        except KeyboardInterrupt as exc:
            interrupted.append(exc)

    thread = Thread(target=invoke)
    thread.start()
    try:
        assert adapter.waiting.wait(timeout=2)
        adapter._channels.close()
    finally:
        adapter.release.set()
        thread.join(timeout=2)
    assert not thread.is_alive()
    assert len(interrupted) == 1
    assert isinstance(interrupted[0].completion_error, CompletionUnknownError)
    assert not hasattr(interrupted[0], "request_result")
    assert not adapter._channels._unresolved_waiters
    assert adapter.commands == [0x20]


@pytest.mark.parametrize("operation", ["read", "read_iterator", "write", "feature"])
def test_session_close_waits_for_active_native_io(operation):  # noqa: C901 - threaded fake device
    class BlockingDevice:
        def __init__(self):
            self.started = Event()
            self.release = Event()
            self.closed = Event()
            self.close_calls = 0

        def _block(self):
            self.started.set()
            assert self.release.wait(timeout=2)
            assert not self.closed.is_set()

        def read(self, size, timeout_ms):
            if operation == "read_iterator":

                def values():
                    self._block()
                    yield from bytes(size)

                return values()
            self._block()
            return bytes(size)

        def write(self, report):
            self._block()
            return len(report)

        def get_feature_report(self, report_id, size):
            self._block()
            return identity_report()

        def close(self):
            self.close_calls += 1
            self.closed.set()

    device = BlockingDevice()
    session = HidApiBackend(device, _identity(), b"fake")
    failures = []

    def invoke():
        try:
            if operation in ("read", "read_iterator"):
                bytes(session._read_report(64, 100))
            elif operation == "write":
                session._write_report(b"\x21" + bytes(63))
            else:
                session.feature_report(1)
        except Exception as exc:
            failures.append(exc)

    worker = Thread(target=invoke)
    closer = Thread(target=session.close)
    second_closer = Thread(target=session.close)
    worker.start()
    try:
        assert device.started.wait(timeout=2)
        closer.start()
        assert not device.closed.wait(timeout=0.05)
        assert session.closed
        with pytest.raises(OSError, match="closed"):
            session._read_report(64, 100)
        with pytest.raises(TransportError, match="closed"):
            session.feature_report(1)
        second_closer.start()
    finally:
        device.release.set()
        worker.join(timeout=2)
        if closer.ident is not None:
            closer.join(timeout=2)
        if second_closer.ident is not None:
            second_closer.join(timeout=2)
    assert not worker.is_alive() and not closer.is_alive()
    assert not second_closer.is_alive()
    assert not failures
    assert device.closed.is_set()
    assert device.close_calls == 1


def test_session_close_failure_is_not_retried_or_hidden():
    class FailedCloseDevice:
        close_calls = 0

        def close(self):
            self.close_calls += 1
            raise OSError("close failed")

    device = FailedCloseDevice()
    session = HidApiBackend(device, _identity(), b"fake")
    for _ in range(2):
        with pytest.raises(TransportError, match="failed to close"):
            session.close()
    assert device.close_calls == 1


def test_session_close_with_zero_timeout_closes_idle_handle():
    class IdleDevice:
        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    device = IdleDevice()
    session = HidApiBackend(device, _identity(), b"fake")

    session.close(native_wait_timeout=0)

    assert device.closed


def test_diagnostic_feature_read_is_rejected_while_the_shared_device_is_busy():
    class BlockingFeatureDevice:
        def __init__(self):
            self.blocked = Event()
            self.release = Event()

        def get_feature_report(self, report_id, _size):
            if report_id == 0x01:
                self.blocked.set()
                assert self.release.wait(timeout=2)
                return identity_report()
            return i2c_info_report()

        def close(self):
            return None

    device = BlockingFeatureDevice()
    session = HidApiBackend(device, _identity(), b"fake")
    blocked = Thread(target=lambda: session.feature_report(0x01))
    blocked.start()
    try:
        assert device.blocked.wait(timeout=2)
        with pytest.raises(NativeWorkerBusyError, match="not attempted"):
            session.diagnostic_feature_report(0x20)
    finally:
        device.release.set()
        blocked.join(timeout=2)
        session.close()
    assert not blocked.is_alive()


def test_blocked_native_write_returns_at_its_independent_deadline(monkeypatch):
    from openhidbus import backend as connection

    class BlockingWriteDevice:
        def __init__(self):
            self.started = Event()
            self.release = Event()

        def write(self, report):
            self.started.set()
            self.release.wait(timeout=2)
            return len(report)

        def close(self):
            return None

    monkeypatch.setattr(connection, "_NATIVE_WRITE_TIMEOUT_S", 0.05)
    device = BlockingWriteDevice()
    session = HidApiBackend(device, _identity(), b"fake")
    with pytest.raises(TimeoutError, match="exceeded"):
        session._write_report(b"\x21" + bytes(63))
    assert device.started.is_set()
    device.release.set()
    session.close(native_wait_timeout=0.2)


@pytest.mark.parametrize("timeout", [-1, True, float("inf"), float("nan"), 10**400, "1"])
def test_session_close_rejects_invalid_native_wait_timeout(timeout):
    session = HidApiBackend(object(), _identity(), b"fake")
    with pytest.raises(ValueError, match="native_wait_timeout"):
        session.close(native_wait_timeout=timeout)
    assert not session.closed


def test_session_close_timeout_preserves_live_handle_until_later_close():
    class BlockingDevice:
        def __init__(self):
            self.started = Event()
            self.release = Event()
            self.closed = False

        def write(self, report):
            self.started.set()
            assert self.release.wait(timeout=2)
            assert not self.closed
            return len(report)

        def close(self):
            self.closed = True

    device = BlockingDevice()
    session = HidApiBackend(device, _identity(), b"fake")
    results = []
    worker = Thread(target=lambda: results.append(session._write_report(b"\x21" + bytes(63))))
    worker.start()
    try:
        assert device.started.wait(timeout=2)
        with pytest.raises(TimeoutError, match="completion may be unknown"):
            session.close(native_wait_timeout=0.1)
        assert session.closed and not device.closed
        with pytest.raises(OSError, match="closed"):
            session._write_report(b"\x21" + bytes(63))
    finally:
        device.release.set()
        worker.join(timeout=2)
    assert not worker.is_alive()
    assert results == [64]
    assert not device.closed
    session.close(native_wait_timeout=0.1)
    assert device.closed


def test_session_close_timeout_preserves_unknown_submitted_request(monkeypatch):
    class BlockingDevice:
        supports_output_input_initiation_ordering = True
        supports_clean_traffic_boundary = True

        def __init__(self):
            self.started = Event()
            self.release = Event()
            self.closed = False
            self.writes = []

        def get_feature_report(self, report_id, size):
            assert report_id == 0x02 and size == 64
            return bytes((0x02, 0)) + bytes(62)

        def write(self, report):
            self.writes.append(report)
            self.started.set()
            assert self.release.wait(timeout=2)
            assert not self.closed
            return len(report)

        def close(self):
            self.closed = True

    device = BlockingDevice()
    monkeypatch.setattr(HidApiBackend, "_boottime", staticmethod(lambda: 0.0))
    session = HidApiBackend(device, _identity(), b"fake", bus_io=True)
    session.complete_discovery()
    channel = session.channel(0x21, 64, 100)
    failures = []

    def exchange():
        try:
            channel.exchange(lambda seq: I2cClock(seq, 100_000))
        except Exception as exc:
            failures.append(exc)

    worker = Thread(target=exchange)
    worker.start()
    try:
        assert device.started.wait(timeout=2)
        with pytest.raises(TimeoutError):
            session.close(native_wait_timeout=0)
        assert not device.closed
    finally:
        device.release.set()
        worker.join(timeout=2)
    assert not worker.is_alive()
    assert len(failures) == 1 and isinstance(failures[0], CompletionUnknownError)
    assert len(device.writes) == 1
    session.close(native_wait_timeout=0.1)
    assert device.closed


def test_session_close_timeout_does_not_wait_for_concurrent_close():
    class BlockingCloseDevice:
        def __init__(self):
            self.started = Event()
            self.release = Event()
            self.close_calls = 0

        def close(self):
            self.close_calls += 1
            self.started.set()
            assert self.release.wait(timeout=2)

    device = BlockingCloseDevice()
    session = HidApiBackend(device, _identity(), b"fake")
    closer = Thread(target=session.close)
    closer.start()
    try:
        assert device.started.wait(timeout=2)
        with pytest.raises(TimeoutError, match="another HID close"):
            session.close(native_wait_timeout=0)
    finally:
        device.release.set()
        closer.join(timeout=2)
    assert not closer.is_alive()
    session.close(native_wait_timeout=0)
    assert device.close_calls == 1


def test_interrupted_session_close_can_be_completed_after_native_io(monkeypatch):
    class BlockingDevice:
        def __init__(self):
            self.started = Event()
            self.release = Event()
            self.closed = False

        def read(self, size, timeout_ms):
            self.started.set()
            assert self.release.wait(timeout=2)
            assert not self.closed
            return bytes(size)

        def close(self):
            self.closed = True

    device = BlockingDevice()
    session = HidApiBackend(device, _identity(), b"fake")
    worker = Thread(target=lambda: session._read_report(64, 100))
    worker.start()
    try:
        assert device.started.wait(timeout=2)
        original_wait = session._native_condition.wait

        def interrupt(_timeout=None):
            raise KeyboardInterrupt()

        monkeypatch.setattr(session._native_condition, "wait", interrupt)
        with pytest.raises(KeyboardInterrupt):
            session.close()
        assert session.closed and not device.closed
        monkeypatch.setattr(session._native_condition, "wait", original_wait)
    finally:
        device.release.set()
        worker.join(timeout=2)
    assert not worker.is_alive()
    session.close()
    assert device.closed


def test_interrupted_end_handoff_retains_provisional_response_until_deadline():
    class InterruptedWriteAdapter(ReportAdapter):
        clock_calls = 0

        def _write_report(self, report):
            super()._write_report(report)
            raise KeyboardInterrupt()

        def _boottime(self):
            self.clock_calls += 1
            return 100.0 if self.clock_calls >= 5 else 0.0

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = InterruptedWriteAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)
    with pytest.raises(KeyboardInterrupt) as caught:
        channel.transfer(0x50, b"\x10", 0)
    assert not hasattr(caught.value, "request_result")
    assert isinstance(caught.value.completion_error, CompletionUnknownError)
    waiter = adapter._channels._unresolved_waiters[0x21]
    assert waiter.provisional and waiter.result is not None
    with pytest.raises(TransportError, match="delivery is unresolved"):
        channel.transfer(0x50, b"\x20", 0)
    assert adapter.commands == [0x20]


def test_fragmented_request_is_rejected_without_starting_output():
    from openhidbus.ohbp.i2c_commands import I2cTransfer
    from openhidbus.ohbp.i2c_info import I2cCapabilities

    adapter = ReportAdapter()
    channel = adapter.channel(0x21, 75, 100)
    caps = I2cCapabilities(65, 65, 75)
    with pytest.raises(UnsupportedOperationError, match="fragmented Output") as caught:
        channel.exchange(lambda seq: I2cTransfer(seq, 0x50, bytes(65), 0, caps))
    assert caught.value.request_not_submitted
    assert adapter.commands == []
    with pytest.raises(UnsupportedOperationError):
        channel.exchange(lambda seq: I2cTransfer(seq, 0x50, bytes(65), 0, caps))
    assert adapter.commands == []


@pytest.mark.parametrize("command", [0x21, 0x41, 0x43])
def test_interrupted_control_response_is_verified_before_later_bus_work(command):
    class InterruptedControlAdapter(ReportAdapter):
        interrupted = False

        def _read_report(self, size, timeout_ms):
            if self.commands[-1] == command and not self.interrupted:
                self.interrupted = True
                raise KeyboardInterrupt()
            return super()._read_report(size, timeout_ms)

    if command == 0x21:
        info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
        adapter = InterruptedControlAdapter(i2c_info=info)
        channel = HidI2cChannel(adapter, info, rate_hz=100_000)

        def invoke():
            return channel.transfer(0x50, b"\x10", 0)
    else:
        info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
        adapter = InterruptedControlAdapter(spi_info=info)
        channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)

        def invoke():
            return channel.exchange(
                0, 0, False, False, 1_000_000, b"\x10", 0, settings=SpiSettings(0)
            )

    with pytest.raises(KeyboardInterrupt) as caught:
        invoke()
    assert hasattr(caught.value, "request_result")
    invoke()
    assert adapter.commands.count(command) == 1
    assert adapter.commands[-1] == (0x20 if command == 0x21 else 0x40)


def test_interruption_after_committed_response_preserves_result():
    class InterruptAfterResponseAdapter(ReportAdapter):
        clock_calls = 0

        def _boottime(self):
            self.clock_calls += 1
            if self.clock_calls == 3:
                self._channels._dispatch_input(self.responses.popleft())
                raise KeyboardInterrupt()
            return 0.0

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = InterruptAfterResponseAdapter(i2c_info=info)
    channel = adapter.channel(0x21, info.capabilities.max_message_size, info.operation_ms)
    with pytest.raises(KeyboardInterrupt) as caught:
        channel.exchange(lambda seq: I2cClock(seq, 100_000))
    assert caught.value.request_result == (0, 100_000)
    channel.confirm_info(lambda: None)
    assert adapter.commands == [0x21]


def test_bus_interruption_preserves_committed_transfer_progress():
    class InterruptAfterResponseAdapter(ReportAdapter):
        clock_calls = 0

        def _boottime(self):
            self.clock_calls += 1
            if self.clock_calls == 3:
                self._channels._dispatch_input(self.responses.popleft())
                raise KeyboardInterrupt()
            return 0.0

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = InterruptAfterResponseAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)
    with pytest.raises(KeyboardInterrupt) as caught:
        channel.transfer(0x50, b"\x10", 2)
    result = caught.value.request_result
    assert (result.status, result.write_count, result.read_data) == (0, 1, b"\x00\x00")
    assert adapter.commands == [0x20]


@pytest.mark.parametrize("command", [0x43, 0x41])
def test_interrupted_spi_info_check_can_be_completed_on_next_call(monkeypatch, command):
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    confirm_info = channel._transport.confirm_info

    def interrupt_once(verify):
        if adapter.commands[-1] == command:
            raise KeyboardInterrupt()
        return confirm_info(verify)

    monkeypatch.setattr(channel._transport, "confirm_info", interrupt_once)
    with pytest.raises(KeyboardInterrupt):
        channel.exchange(0, 0, False, False, 1_000_000, b"\x9f", 1, settings=SpiSettings(0))
    assert adapter.commands.count(command) == 1
    monkeypatch.setattr(channel._transport, "confirm_info", confirm_info)
    assert (
        channel.exchange(0, 0, False, False, 1_000_000, b"\x00", 1, settings=SpiSettings(0)).data
        == b"\xa5"
    )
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
    assert (
        HidI2cChannel(adapter, adapter.i2c_infos[0], rate_hz=100_000).transfer(0x50, b"\x10", 0)
        == b""
    )


@pytest.mark.parametrize("invalid_input", [None, b"\xff", b"\x21"])
def test_input_failure_scope_and_later_calls(invalid_input):  # noqa: C901 - failure matrix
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
                if not self.both_written.is_set():
                    self.wait_for_pending_handoff()
                    return b""
                self.fail_read = False
                if invalid_input is not None:
                    if invalid_input == b"\x21":
                        self.responses.remove(next(r for r in self.responses if r[0] == 0x21))
                    return invalid_input
                raise OSError("HID read failed")
            return super()._read_report(size, timeout_ms)

    identity = _identity()
    info0 = replace(I2cInfo.from_report(identity, 0, i2c_info_report()), state=0)
    report1 = bytearray(i2c_info_report())
    report1[0] = 0x22
    info1 = replace(I2cInfo.from_report(identity, 1, bytes(report1)), state=0)
    adapter = FailedReadAdapter(info0)
    adapter.i2c_infos[1] = info1
    channels = [HidI2cChannel(adapter, info, rate_hz=100_000) for info in (info0, info1)]
    for channel in channels:
        channel._state.clock_confirmed = True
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
    expected_ids = (0x21,) if invalid_input == b"\x21" else (0x21, 0x23)
    assert len(errors) == len(expected_ids)
    assert all(error.affected_report_ids == expected_ids for error in errors)
    assert sorted(adapter.feature_reads) == [report_id - 1 for report_id in expected_ids]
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
    channel0 = HidI2cChannel(adapter, info0, rate_hz=100_000)
    with pytest.raises(CompletionUnknownError):
        channel0.transfer(0x50, b"\x10", 0)
    adapter.responses.clear()
    channel1 = HidI2cChannel(adapter, info1, rate_hz=100_000)
    assert channel1.transfer(0x50, b"\x20", 0) == b""
    assert adapter.feature_reads == [0x20, 0x22, 0x22]


def test_unsolicited_input_for_unopened_advertised_channel_only_blocks_that_channel():
    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ReportAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)

    adapter._channels._dispatch_input(b"\x41")

    assert channel.transfer(0x50, b"\x10", 0) == b""
    spi = adapter.channel(0x41, 64, 100)
    with pytest.raises(TransportError, match="delivery is unresolved"):
        spi.recover(lambda: None, spi.generation())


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


def test_read_is_not_started_after_deadline_waiting_for_shared_reader():
    class ContendedReadAdapter(ReportAdapter):
        now = 0.0
        clock_calls = 0

        def __init__(self, info):
            super().__init__(i2c_info=info)
            self.before_lock = Event()
            self.read_called = False

        def _boottime(self):
            self.clock_calls += 1
            if self.clock_calls == 3:
                self.before_lock.set()
            return self.now

        def _read_report(self, size, timeout_ms):
            self.read_called = True
            return super()._read_report(size, timeout_ms)

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ContendedReadAdapter(info)
    channel, _ = _prepared_i2c_channel(adapter)
    errors = []

    def invoke():
        try:
            channel.transfer(0x50, b"\x10", 0)
        except CompletionUnknownError as exc:
            errors.append(exc)

    adapter._channels._read_lock.acquire()
    worker = Thread(target=invoke)
    worker.start()
    try:
        assert adapter.before_lock.wait(timeout=2)
        adapter.now = 100.0
    finally:
        adapter._channels._read_lock.release()
        worker.join(timeout=2)
    assert not worker.is_alive()
    assert len(errors) == 1
    assert not adapter.read_called
    assert adapter.commands == [0x20]


def test_waiter_times_out_when_shared_reader_remains_blocked():
    class BlockedReaderAdapter(ReportAdapter):
        clock_calls = 0

        def _boottime(self):
            self.clock_calls += 1
            return 100.0 if self.clock_calls >= 4 else 0.0

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = BlockedReaderAdapter(i2c_info=info)
    channel, _ = _prepared_i2c_channel(adapter)
    errors = []

    def invoke():
        try:
            channel.transfer(0x50, b"\x10", 0)
        except CompletionUnknownError as exc:
            errors.append(exc)

    adapter._channels._read_lock.acquire()
    worker = Thread(target=invoke)
    worker.start()
    try:
        worker.join(timeout=1)
        assert not worker.is_alive()
        assert len(errors) == 1
        assert adapter.commands == [0x20]
    finally:
        adapter._channels._read_lock.release()
        worker.join(timeout=2)


@pytest.mark.parametrize(
    "ticks",
    [
        (0.0, 0.0, 0.0, 40.0),
        (0.0, 0.0, 0.0, 0.0, 40.0),
    ],
)
def test_response_not_committed_after_total_wait(ticks):
    class LateReadAdapter(ReportAdapter):
        def __init__(self, info):
            super().__init__(i2c_info=info)
            self.ticks = iter(ticks)

        def _boottime(self):
            return next(self.ticks)

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = LateReadAdapter(info)
    channel, _ = _prepared_i2c_channel(adapter)

    with pytest.raises(CompletionUnknownError) as caught:
        channel.transfer(0x50, b"\x10", 0)

    assert isinstance(caught.value.__cause__, TimeoutError)
    assert adapter.commands == [0x20]


def test_shared_reader_uses_each_waiters_own_total_wait_limit():
    class DifferentDeadlinesAdapter(ReportAdapter):
        def __init__(self, info):
            super().__init__(i2c_info=info)
            self.now = 0.0
            self.first_read = Event()
            self.both_written = Event()

        def _boottime(self):
            return self.now

        def _write_report(self, report):
            result = super()._write_report(report)
            if len(self.commands) == 2:
                self.now = 32 + info0.operation_ms / 1000
                self.both_written.set()
            return result

        def _read_report(self, size, timeout_ms):
            if not self.first_read.is_set():
                self.now = 10.0
                self.first_read.set()
                self.wait_for_pending_handoff()
                return b""
            assert self.both_written.wait(timeout=2)
            return super()._read_report(size, timeout_ms)

    identity = _identity()
    info0 = replace(I2cInfo.from_report(identity, 0, i2c_info_report()), state=0)
    report1 = bytearray(i2c_info_report())
    report1[0] = 0x22
    info1 = replace(I2cInfo.from_report(identity, 1, bytes(report1)), state=0)
    adapter = DifferentDeadlinesAdapter(info0)
    adapter.i2c_infos[1] = info1
    channels = [HidI2cChannel(adapter, info, rate_hz=100_000) for info in (info0, info1)]
    for channel in channels:
        channel._state.clock_confirmed = True
    outcomes = {}

    def transfer(index):
        try:
            outcomes[index] = channels[index].transfer(0x50, b"\x10", 0)
        except CompletionUnknownError as exc:
            outcomes[index] = exc

    first = Thread(target=transfer, args=(0,))
    second = Thread(target=transfer, args=(1,))
    first.start()
    assert adapter.first_read.wait(timeout=2)
    second.start()
    first.join(timeout=3)
    second.join(timeout=3)

    assert not first.is_alive() and not second.is_alive()
    assert isinstance(outcomes[0], CompletionUnknownError)
    assert isinstance(outcomes[0].__cause__, TimeoutError)
    assert outcomes[1] == b""


def test_response_dispatched_at_deadline_is_not_reported_as_timeout():
    class DeadlineResponseAdapter(ReportAdapter):
        channel_dispatcher = None
        clock_calls = 0

        def _boottime(self):
            self.clock_calls += 1
            if self.clock_calls <= 2:
                return 0.0
            assert self.channel_dispatcher is not None
            self.channel_dispatcher._dispatch_input(self.responses.popleft())
            return 40.0

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = DeadlineResponseAdapter(i2c_info=info)
    adapter.i2c_infos[0] = replace(info, state=0)
    channel = HidI2cChannel(adapter, adapter.i2c_infos[0], rate_hz=100_000)
    channel._state.clock_confirmed = True
    adapter.channel_dispatcher = adapter._channels

    assert channel.transfer(0x50, b"\x10", 0) == b""
    assert not adapter._channels._session_failed


@pytest.mark.parametrize("observed_at", [None, 40.0])
def test_fragmented_request_rejects_before_early_input_can_arrive(observed_at):
    from openhidbus.ohbp.i2c_commands import I2cTransfer
    from openhidbus.ohbp.i2c_info import I2cCapabilities

    class EarlyInputAdapter(ReportAdapter):
        def _write_report(self, report):
            self.commands.append(report)
            if len(self.commands) == 1:
                request = StreamHeader.decode(report[4 : 4 + report[3]])
                message = StreamHeader(
                    request.seq, request.cmd, 0, request.write_count, 0, request.target
                ).encode()
                self._channels._dispatch_input(
                    fragment_message(0x21, message, 75)[0], observed_at=observed_at
                )
            return len(report)

    adapter = EarlyInputAdapter()
    channel = adapter.channel(0x21, 75, 100)
    caps = I2cCapabilities(65, 65, 75)
    with pytest.raises(UnsupportedOperationError, match="fragmented Output"):
        channel.exchange(lambda seq: I2cTransfer(seq, 0x50, bytes(65), 0, caps))
    assert adapter.commands == []


def test_hid_session_rejects_multi_report_request_without_native_output():
    from openhidbus.ohbp.i2c_commands import I2cTransfer
    from openhidbus.ohbp.i2c_info import I2cCapabilities

    class RecordingDevice:
        supports_output_input_initiation_ordering = True
        supports_clean_traffic_boundary = True

        def __init__(self):
            self.reports = []

        def get_feature_report(self, report_id, _size):
            return bytes((report_id, 0)) + bytes(62)

        def write(self, report):
            self.reports.append(bytes(report))
            if len(self.reports) == 2:
                raise OSError("stop after the last report")
            return len(report)

        def close(self):
            return None

    device = RecordingDevice()
    session = HidApiBackend(device, _identity(), b"fake", bus_io=True)
    session.complete_discovery()
    channel = session.channel(0x21, 75, 100)
    capabilities = I2cCapabilities(65, 65, 75)

    with pytest.raises(UnsupportedOperationError, match="fragmented Output"):
        channel.exchange(lambda seq: I2cTransfer(seq, 0x50, bytes(65), 0, capabilities))
    session.close()

    assert device.reports == []


def test_fragmented_request_is_rejected_before_total_wait_clock():
    from openhidbus.ohbp.i2c_commands import I2cTransfer
    from openhidbus.ohbp.i2c_info import I2cCapabilities

    class SlowFirstWrite(ReportAdapter):
        def _boottime(self):
            return 40.0 if self.commands else 0.0

        def _write_report(self, report):
            self.commands.append(report)
            return len(report)

    adapter = SlowFirstWrite()
    channel = adapter.channel(0x21, 75, 100)
    caps = I2cCapabilities(65, 65, 75)
    with pytest.raises(UnsupportedOperationError, match="fragmented Output"):
        channel.exchange(lambda seq: I2cTransfer(seq, 0x50, bytes(65), 0, caps))

    assert adapter.commands == []


@pytest.mark.parametrize("short_write", [False, True])
def test_response_during_end_write_is_provisional_until_write_finishes(short_write):
    class ProvisionalAdapter(ReportAdapter):
        def _write_report(self, report):
            request = StreamHeader.decode(report[4 : 4 + report[3]])
            message = StreamHeader(request.seq, request.cmd, 0, 0, 0, 0).encode() + (
                100_000
            ).to_bytes(4, "little")
            self._channels._dispatch_input(fragment_message(0x21, message, 64)[0])
            assert not self._channels._waiters[0x21].event.is_set()
            return len(report) - int(short_write)

    adapter = ProvisionalAdapter()
    channel = adapter.channel(0x21, 64, 100)
    if short_write:
        with pytest.raises(CompletionUnknownError):
            channel.exchange(lambda seq: I2cClock(seq, 100_000))
        with pytest.raises(TransportError, match="delivery"):
            channel.recover(lambda: None, channel.generation())
    else:
        assert channel.exchange(lambda seq: I2cClock(seq, 100_000)) == (0, 100_000)


def test_response_before_end_native_invocation_is_not_attributed():
    class QueuedEndAdapter(ReportAdapter):
        def _write_report_with_deadline(self, report, deadline, *, on_start=None):
            request = StreamHeader.decode(report[4 : 4 + report[3]])
            message = StreamHeader(request.seq, request.cmd, 0, 0, 0, 0).encode() + (
                100_000
            ).to_bytes(4, "little")
            self._channels._dispatch_input(fragment_message(0x21, message, 64)[0])
            if on_start is not None:
                on_start()
            self.commands.append(request.cmd)
            return len(report)

    adapter = QueuedEndAdapter()
    channel = adapter.channel(0x21, 64, 100)

    with pytest.raises(CompletionUnknownError) as caught:
        channel.exchange(lambda seq: I2cClock(seq, 100_000))
    assert isinstance(caught.value.__cause__, TransportError)
    assert "before END native invocation" in str(caught.value.__cause__)
    assert adapter.commands == [0x21]
    with pytest.raises(TransportError, match="delivery"):
        channel.recover(lambda: None, channel.generation())


def test_provisional_response_is_not_committed_after_write_exceeds_total_wait():
    class SlowWriteAdapter(ReportAdapter):
        now = 0.0

        def _boottime(self):
            return self.now

        def _write_report(self, report):
            request = StreamHeader.decode(report[4 : 4 + report[3]])
            message = StreamHeader(request.seq, request.cmd, 0, 0, 0, 0).encode() + (
                100_000
            ).to_bytes(4, "little")
            self._channels._dispatch_input(fragment_message(0x21, message, 64)[0])
            self.now = 40.0
            return len(report)

    adapter = SlowWriteAdapter()
    channel = adapter.channel(0x21, 64, 100)
    with pytest.raises(CompletionUnknownError):
        channel.exchange(lambda seq: I2cClock(seq, 100_000))
    with pytest.raises(TransportError, match="delivery"):
        channel.recover(lambda: None, channel.generation())


def test_closing_one_handle_waits_for_its_operation_without_closing_another():
    class BlockingAdapter(ReportAdapter):
        def __init__(self, i2c_info):
            super().__init__(i2c_info=i2c_info)
            self.writing = Event()
            self.release = Event()

        def _write_report(self, report):
            if not self.writing.is_set():
                self.writing.set()
                assert self.release.wait(timeout=2)
            return super()._write_report(report)

    info = replace(I2cInfo.from_report(_identity(), 0, i2c_info_report()), state=0)
    adapter = BlockingAdapter(info)
    first = HidI2cChannel(adapter, info, rate_hz=100_000)
    second = HidI2cChannel(adapter, info, rate_hz=100_000)
    results = []
    transfer = Thread(target=lambda: results.append(first.transfer(0x50, b"\x10", 0)))
    closed = Event()
    closer = Thread(target=lambda: (first.close(), closed.set()))
    transfer.start()
    assert adapter.writing.wait(timeout=2)
    closer.start()
    assert not closed.wait(timeout=0.05)
    adapter.release.set()
    transfer.join(timeout=2)
    closer.join(timeout=2)
    assert not transfer.is_alive() and not closer.is_alive()
    assert results == [b""]
    with pytest.raises(ValueError, match="closed"):
        first.transfer(0x50, b"\x10", 0)
    assert second.transfer(0x50, b"\x10", 0) == b""


@pytest.mark.parametrize("expired", [False, True])
def test_session_close_reports_unknown_for_pending_request_and_blocks_reuse(expired):
    class ClosingAdapter(ReportAdapter):
        now = 0.0

        def __init__(self, i2c_info):
            super().__init__(i2c_info=i2c_info)
            self.reading = Event()
            self.release = Event()

        def _read_report(self, size, timeout_ms):
            self.reading.set()
            assert self.release.wait(timeout=2)
            return []

        def _boottime(self):
            return self.now

    info = replace(I2cInfo.from_report(_identity(), 0, i2c_info_report()), state=0)
    adapter = ClosingAdapter(info)
    channel = HidI2cChannel(adapter, info, rate_hz=100_000)
    failures = []

    def transfer():
        try:
            channel.transfer(0x50, b"\x10", 0)
        except Exception as exc:
            failures.append(exc)

    thread = Thread(target=transfer)
    thread.start()
    assert adapter.reading.wait(timeout=2)
    if expired:
        adapter.now = (info.operation_ms + 31_000) / 1000
    adapter._channels.close()
    adapter.release.set()
    thread.join(timeout=2)
    assert not thread.is_alive()
    assert len(failures) == 1
    assert isinstance(failures[0], CompletionUnknownError)
    assert isinstance(failures[0].__cause__, TimeoutError if expired else TransportError)
    with pytest.raises(TransportError, match="closed"):
        channel.transfer(0x50, b"\x10", 0)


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
            request = StreamHeader.decode(report[4 : 4 + report[3]])
            if request.cmd == 0x20:
                self.transfer_write_count += 1
                if self.transfer_write_count == 2:
                    self.both_transfers_written.set()
            return written

        def _read_report(self, size, timeout_ms):
            if not self.first_read_started.is_set():
                self.first_read_started.set()
                # The second request's END waits for this read to finish.
                self.wait_for_pending_handoff()
                assert self.transfer_write_count == 1
                return b""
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
        channel: HidI2cChannel(adapter, adapter.i2c_infos[channel], rate_hz=100_000)
        for channel in (0, 1)
    }
    for channel in channels.values():
        channel._state.clock_confirmed = True
    results = {}
    failures = []

    def transfer(channel_id):
        try:
            results[channel_id] = channels[channel_id].transfer(0x50, b"\x10", 0)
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


def test_response_from_read_overlapping_end_handoff_is_not_attributed():
    class OverlappingReadAdapter(ReportAdapter):
        def __init__(self, i2c_info):
            super().__init__(i2c_info=i2c_info)
            self.read_started = Event()
            self.second_written = Event()
            self.first_read = True

        def _write_report(self, report):
            written = super()._write_report(report)
            if report[0] == 0x23:
                self.second_written.set()
            return written

        def _read_report(self, size, timeout_ms):
            if self.first_read:
                self.first_read = False
                self.read_started.set()
                assert self.second_written.wait(timeout=2)
                return self.responses.pop()
            return super()._read_report(size, timeout_ms)

    identity = _identity()
    info0 = replace(I2cInfo.from_report(identity, 0, i2c_info_report()), state=0)
    report1 = bytearray(i2c_info_report())
    report1[0] = 0x22
    info1 = replace(I2cInfo.from_report(identity, 1, bytes(report1)), state=0)
    adapter = OverlappingReadAdapter(info0)
    adapter.i2c_infos[1] = info1
    # Model an expired handoff wait, which falls back to the overlap check.
    adapter._channels._await_read_idle_locked = lambda deadline: None
    first = HidI2cChannel(adapter, info0, rate_hz=100_000)
    second = HidI2cChannel(adapter, info1, rate_hz=100_000)
    first._state.clock_confirmed = True
    second._state.clock_confirmed = True
    results = {}

    def transfer(name, channel):
        try:
            results[name] = channel.transfer(0x50, b"\x10", 0)
        except Exception as exc:
            results[name] = exc

    first_thread = Thread(target=transfer, args=("first", first))
    second_thread = Thread(target=transfer, args=("second", second))
    first_thread.start()
    assert adapter.read_started.wait(timeout=2)
    second_thread.start()
    first_thread.join(timeout=3)
    second_thread.join(timeout=3)
    assert not first_thread.is_alive() and not second_thread.is_alive()
    assert results["first"] == b""
    assert isinstance(results["second"], CompletionUnknownError)
    with pytest.raises(TransportError, match="delivery is unresolved"):
        second.transfer(0x50, b"\x20", 0)
    assert adapter.commands == [0x20, 0x20]


def _ready_i2c_exchange():
    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ReportAdapter(i2c_info=info)
    channel = HidI2cChannel(adapter, info, rate_hz=100_000)
    channel.transfer(0x50, b"\x10", 0)
    adapter.commands.clear()

    def exchange():
        return adapter._channels.exchange(
            0x21,
            info.operation_ms,
            lambda seq: I2cTransfer(seq, 0x50, b"\x10", 0, info.capabilities),
        )

    return adapter, exchange


@pytest.mark.parametrize(
    ("prepare", "message"),
    [
        (lambda channels: channels.close(), "closed"),
        (lambda channels: setattr(channels, "_reset_barrier", True), "reset barrier"),
        (lambda channels: channels._fail_session(TransportError("lost")), "status must be checked"),
        (lambda channels: channels._unresolved_delivery.add(0x21), "delivery is unresolved"),
        (
            lambda channels: channels._unresolved_channel_recovery.add(0x21),
            "recovery is unresolved",
        ),
    ],
)
def test_exchange_admission_refuses_before_output(prepare, message):
    adapter, exchange = _ready_i2c_exchange()
    prepare(adapter._channels)

    with pytest.raises(TransportError, match=message):
        exchange()

    assert adapter.commands == []


def test_unexpected_failure_after_output_reports_completion_unknown():
    adapter, exchange = _ready_i2c_exchange()
    boottime = adapter._boottime

    def failing_boottime():
        if adapter.commands:
            raise RuntimeError("clock failed")
        return boottime()

    adapter._boottime = failing_boottime

    with pytest.raises(CompletionUnknownError, match="completion is unknown") as caught:
        exchange()

    assert isinstance(caught.value.__cause__, RuntimeError)
    assert adapter.commands == [0x20]
    adapter._boottime = boottime
    with pytest.raises(TransportError):
        exchange()
    assert adapter.commands == [0x20]
