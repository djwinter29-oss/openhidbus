# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
# Copyright (c) 2027 Ji Dong

"""SPI host channel behavior with a report-level fake HID endpoint."""

from dataclasses import replace
from threading import Event

import pytest

from openhidbus import ChannelResetAuthorization
from openhidbus.errors import (
    CompletionUnknownError,
    DeviceError,
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
)
from openhidbus.ohbp._frame import fragment_message
from openhidbus.ohbp._stream import StreamHeader
from openhidbus.ohbp._transport import HidChannels
from openhidbus.ohbp.spi_channel import (
    HidSpiChannel,
    SpiConfigResult,
    SpiSelectEvent,
    SpiSelectOutcome,
    SpiSelectSelection,
    SpiSettings,
)
from openhidbus.ohbp.spi_info import SpiInfo
from openhidbus.spi import SpiDev
from tests.backend.channel_fakes import ReportAdapter, _identity
from tests.fixtures import (
    spi_info_report,
)


def test_spi_transfer_never_prepares_settings_or_clock_implicitly():
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    with pytest.raises(UnsupportedOperationError):
        channel.exchange(0, 0, False, False, 1_000_000, b"\x9f", 1, settings=SpiSettings(0))
    assert adapter.commands == []


def test_spi_channel_reads_through_named_adapter_operation():
    class CaptureAdapter(ReportAdapter):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.named_reads = []

        def _read_spi_channel_feature(self, channel, *, diagnostic=False):
            self.named_reads.append((channel, diagnostic))
            return super()._read_spi_channel_feature(channel, diagnostic=diagnostic)

    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = CaptureAdapter(spi_info=info)
    adapter.get_spi_info(0, diagnostic=True)
    assert adapter.named_reads == [(0, True)]


def test_spi_explicit_configuration_and_clock_then_single_exchange():
    info = SpiInfo.from_report(_identity(), 0, spi_info_report())
    info = replace(info, state=3)
    adapter = ReportAdapter(spi_info=info)

    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    channel.set_config(SpiSettings(0))
    channel.set_clock(1_000_000)
    result = channel.exchange(0, 0, False, False, 1_000_000, b"\x9f", 1, settings=SpiSettings(0))

    assert result.data == b"\xa5"
    assert result.clock_hz == 1_000_000
    assert adapter.commands == [0x43, 0x41, 0x40]
    assert adapter.spi_infos[0].state == 0
    assert adapter.spi_infos[0].settings == 0
    assert not adapter._channels._session_failed


def test_standalone_spi_controls_verify_info_without_reserving_settings():
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    settings = SpiSettings(0, three_wire=True, word_delay_us=3)

    configuration = channel.set_config(settings)
    assert configuration.status == 0
    assert configuration.accepted_settings == settings
    assert configuration.info == adapter.spi_infos[0]
    clock = channel.set_clock(1_000_000)
    assert clock.status == 0
    assert clock.accepted_rate_hz == 1_000_000
    assert clock.info == adapter.spi_infos[0]
    assert adapter.commands == [0x43, 0x41]
    assert adapter.feature_reads == [0x40] * 4

    channel.set_config(settings)
    channel.set_clock(1_000_000)
    assert adapter.commands == [0x43, 0x41, 0x43, 0x41]

    channel.exchange(0, 0, False, False, 1_000_000, b"\x9f", 1, half_duplex=True)
    assert adapter.commands == [0x43, 0x41, 0x43, 0x41, 0x40]
    assert adapter.spi_infos[0].settings == 2


@pytest.mark.parametrize("state", [0, 3])
def test_spi_configuration_clock_drift_blocks_further_output(state):
    class ClockDriftAdapter(ReportAdapter):
        def _write_report(self, report):
            written = super()._write_report(report)
            if self.commands[-1] == 0x43:
                self.spi_infos[0] = replace(self.spi_infos[0], clock_hz=500_000)
            return written

    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=state)
    adapter = ClockDriftAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)

    def invoke():
        return channel.set_config(SpiSettings(0))

    with pytest.raises(TransportError, match="INFO does not confirm") as caught:
        invoke()
    assert caught.value.control_result == 0
    with pytest.raises(TransportError, match="INFO does not confirm"):
        invoke()
    assert adapter.commands == [0x43]
    adapter.spi_infos[0] = replace(adapter.spi_infos[0], clock_hz=info.clock_hz)
    if state == 3:
        channel.set_clock(1_000_000)
    channel.exchange(0, 0, False, False, None, b"\x9f", 1, settings=SpiSettings(0))
    assert adapter.commands == ([0x43, 0x40] if state == 0 else [0x43, 0x41, 0x40])


@pytest.mark.parametrize("interrupted", [False, True])
def test_spi_preserves_confirmed_configuration_after_clock_failure(interrupted):
    class BusyClockAdapter(ReportAdapter):
        interrupted = False

        def _write_report(self, report):
            request = StreamHeader.decode(report[4 : 4 + report[3]])
            if request.cmd == 0x41:
                self.commands.append(request.cmd)
                response = StreamHeader(request.seq, request.cmd, 9, 0, 0, 0).encode()
                self.responses.extend(fragment_message(report[0], response, 64))
                return len(report)
            return super()._write_report(report)

        def _read_report(self, size, timeout_ms):
            if interrupted and self.commands[-1] == 0x41 and not self.interrupted:
                self.interrupted = True
                raise KeyboardInterrupt()
            return super()._read_report(size, timeout_ms)

        def feature_report(self, report_id):
            if self.commands and self.commands[-1] == 0x41:
                raise OSError("status unavailable")
            return super().feature_report(report_id)

    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = BusyClockAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    settings = SpiSettings(0)
    configuration = channel.set_config(settings)
    with pytest.raises(KeyboardInterrupt if interrupted else DeviceError) as caught:
        channel.set_clock(1_000_000)
    error = caught.value
    if interrupted:
        assert error.request_result == (9, None)
    else:
        assert error.status == 9
    assert configuration == SpiConfigResult(0, settings, adapter.spi_infos[0])
    assert len(error.cleanup_errors) == 1
    assert adapter.commands == [0x43, 0x41]


def test_spi_preserves_confirmed_configuration_after_exchange_failure():
    class FailedExchangeAdapter(ReportAdapter):
        def _write_report(self, report):
            request = StreamHeader.decode(report[4 : 4 + report[3]])
            if request.cmd == 0x40:
                self.commands.append(request.cmd)
                response = StreamHeader(request.seq, request.cmd, 9, 0, 0, request.target).encode()
                self.responses.extend(fragment_message(report[0], response, 64))
                return len(report)
            return super()._write_report(report)

    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=0)
    adapter = FailedExchangeAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    configuration = channel.set_config(SpiSettings(0))
    with pytest.raises(DeviceError) as caught:
        channel.exchange(0, 0, False, False, None, b"\x9f", 1, settings=SpiSettings(0))
    assert caught.value.status == 9
    assert configuration == SpiConfigResult(0, SpiSettings(0), adapter.spi_infos[0])
    assert not caught.value.bus_operation_not_submitted
    assert adapter.commands == [0x43, 0x40]


def test_explicit_configuration_result_survives_later_clock_info_failure():
    class FailedClockInfoAdapter(ReportAdapter):
        def feature_report(self, report_id):
            if self.commands and self.commands[-1] == 0x41:
                raise TransportError("clock INFO unavailable")
            return super().feature_report(report_id)

    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = FailedClockInfoAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    configuration = channel.set_config(SpiSettings(0))
    with pytest.raises(TransportError) as caught:
        channel.set_clock(1_000_000)
    assert caught.value.control_result == (0, 1_000_000)
    assert configuration.accepted_settings == SpiSettings(0)
    assert configuration.info.state == 3
    assert adapter.commands == [0x43, 0x41]


@pytest.mark.parametrize(
    ("settings", "error"),
    [
        (SpiSettings(1), ValueError),
        (SpiSettings(0, automatic_select_disabled=True), UnsupportedOperationError),
    ],
)
def test_standalone_spi_configuration_refuses_unsafe_settings(settings, error):
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    with pytest.raises(error):
        channel.set_config(settings)
    assert adapter.commands == []


def test_standalone_spi_clock_rejects_invalid_ceiling_without_output():
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    with pytest.raises(ValueError):
        channel.set_clock(0)
    assert adapter.commands == []


@pytest.mark.parametrize(
    ("command", "control_result"),
    [
        (0x41, (0, 1_000_000)),
        (0x43, 0),
    ],
)
def test_standalone_spi_info_failure_preserves_result_and_does_not_replay(command, control_result):
    class FailedInfoAdapter(ReportAdapter):
        fail_info = True

        def feature_report(self, report_id):
            if self.fail_info and self.commands and self.commands[-1] == command:
                raise OSError("INFO unavailable")
            return super().feature_report(report_id)

    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = FailedInfoAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    with pytest.raises(OSError, match="INFO unavailable") as caught:
        if command == 0x41:
            channel.set_clock(1_000_000)
        else:
            channel.set_config(SpiSettings(0))
    assert caught.value.control_result == control_result
    assert adapter.commands == [command]
    adapter.fail_info = False
    if command == 0x41:
        channel.set_config(SpiSettings(0))
    else:
        channel.set_clock(1_000_000)
    channel.exchange(0, 0, False, False, 1_000_000, b"\x9f", 1, settings=SpiSettings(0))
    assert adapter.commands.count(command) == 1
    assert adapter.commands[-1] == 0x40


@pytest.mark.parametrize("command", [0x41, 0x43])
def test_standalone_spi_unknown_control_outcome_blocks_reuse(command):
    class MalformedControlAdapter(ReportAdapter):
        def _write_report(self, report):
            written = super()._write_report(report)
            malformed = bytearray(self.responses[0])
            malformed[1] |= 0x80
            self.responses[0] = bytes(malformed)
            return written

    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = MalformedControlAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)

    def invoke():
        if command == 0x41:
            channel.set_clock(1_000_000)
        else:
            channel.set_config(SpiSettings(0))

    with pytest.raises(CompletionUnknownError):
        invoke()
    with pytest.raises(UnsupportedOperationError, match="outcome is unknown"):
        invoke()
    assert adapter.commands == [command]


def test_native_spi_half_duplex_and_fill_are_sent_in_one_exchange():
    class CaptureAdapter(ReportAdapter):
        def __init__(self, info):
            super().__init__(spi_info=info)
            self.exchange_messages = []

        def _write_report(self, report):
            message = report[4 : 4 + report[3]]
            if StreamHeader.decode(message).cmd == 0x40:
                self.exchange_messages.append(message)
            return super()._write_report(report)

    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = CaptureAdapter(info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    channel.set_config(SpiSettings(0))
    channel.set_clock(1_000_000)
    result = channel.exchange(
        0,
        0,
        False,
        False,
        1_000_000,
        b"\x9f",
        2,
        half_duplex=True,
        fill=0xFF,
        settings=SpiSettings(0),
    )

    assert result.data == b"\xa5\xa5"
    assert adapter.commands == [0x43, 0x41, 0x40]
    assert len(adapter.exchange_messages) == 1
    message = adapter.exchange_messages[0]
    assert StreamHeader.decode(message).target & 0x1000
    assert message[10:] == b"\xff\x9f"


def test_native_spi_rejects_fragmented_output_before_preparation():
    original = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    capabilities = replace(
        original.capabilities, max_write=60, max_exchange=60, max_message_size=71
    )
    info = replace(original, capabilities=capabilities)
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)

    with pytest.raises(UnsupportedOperationError, match="fragmented Output"):
        channel.exchange(
            0,
            0,
            False,
            False,
            1_000_000,
            bytes(info.capabilities.max_write),
            0,
            settings=SpiSettings(0),
        )

    assert adapter.commands == []


@pytest.mark.parametrize("half_duplex, fill", [(1, 0), (False, 256), (False, True)])
def test_native_spi_rejects_invalid_exchange_options_before_output(half_duplex, fill):
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    with pytest.raises(ValueError):
        channel.exchange(
            0,
            0,
            False,
            False,
            1_000_000,
            b"\x9f",
            1,
            half_duplex=half_duplex,
            fill=fill,
            settings=SpiSettings(0),
        )
    assert adapter.commands == []


def test_native_spi_half_duplex_checks_total_clocks_before_output():
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    info = replace(info, capabilities=replace(info.capabilities, max_exchange=8))
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    with pytest.raises(ValueError, match="max_exchange"):
        channel.exchange(
            0,
            0,
            False,
            False,
            1_000_000,
            b"\x00" * 8,
            1,
            half_duplex=True,
            settings=SpiSettings(0),
        )
    assert adapter.commands == []


def test_native_spi_preserves_current_settings_when_not_specified():
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    info = replace(
        info,
        capabilities=replace(info.capabilities, cs_high=0),
        settings=2,
        post_transfer_delay_us=7,
        word_delay_us=3,
    )
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)

    channel.set_clock(1_000_000)
    channel.exchange(0, 0, False, False, 1_000_000, b"\x9f", 1, half_duplex=True)
    assert adapter.commands == [0x41, 0x40]
    assert adapter.spi_infos[0].settings == 2
    assert adapter.spi_infos[0].post_transfer_delay_us == 7
    assert adapter.spi_infos[0].word_delay_us == 3


def test_spidev_without_speed_uses_reported_clock_and_settings():
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3, settings=0)
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, info.capabilities.cs_high, no_external_selects=True)
    channel.set_clock(info.clock_hz)
    with SpiDev(channel, 0) as spi:
        assert spi.xfer2([0x9F]) == [0xA5]
        assert spi.committed_speed_hz == info.clock_hz
    assert adapter.commands == [0x41, 0x40]
    assert adapter.spi_infos[0].word_delay_us == info.word_delay_us
    assert adapter.spi_infos[0].post_transfer_delay_us == info.post_transfer_delay_us


def test_spidev_ready_channel_without_speed_does_not_send_clock():
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=0, settings=0)
    adapter = ReportAdapter(spi_info=info)
    adapter._channels = HidChannels(
        adapter,
        supports_output_input_initiation_ordering=True,
        supports_clean_traffic_boundary=True,
    )
    channel = HidSpiChannel(adapter, info, info.capabilities.cs_high, no_external_selects=True)

    with SpiDev(channel, 0) as spi:
        assert spi.xfer2([0x9F]) == [0xA5]
        assert spi.committed_speed_hz == info.clock_hz

    assert adapter.commands == [0x40]
    assert adapter.spi_infos[0].clock_hz == info.clock_hz


def test_spi_resettable_channel_exposes_state_without_output():
    state = 1
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=state)
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, info.capabilities.cs_high, no_external_selects=True)

    with pytest.raises(TransportError, match="recovery is unresolved"):
        channel.exchange(0, 0, False, False, None, b"\x9f", 1)

    assert adapter.commands == []


@pytest.mark.parametrize("state", [2])
def test_spi_resetting_channel_is_not_opened(state):
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=state)
    adapter = ReportAdapter(spi_info=info)

    with pytest.raises(UnsupportedOperationError) as caught:
        HidSpiChannel(adapter, info, info.capabilities.cs_high, no_external_selects=True)

    assert caught.value.channel_info.state == state
    assert adapter.commands == []


def test_spi_authorized_reset_verifies_post_reset_info():
    info = replace(
        SpiInfo.from_report(_identity(), 0, spi_info_report()),
        state=1,
        settings=0,
    )
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, info.capabilities.cs_high, no_external_selects=True)

    result = channel.reset(ChannelResetAuthorization(True, True, clock_was_set=True))

    assert result.status == 0
    assert result.channel_info.state == 0
    assert adapter.commands == [0x42]
    assert not adapter._channels._unresolved_channel_recovery


def test_spi_external_select_uses_caller_coordinator():
    class Coordinator:
        def __init__(self):
            self.prepared = []
            self.finished = []
            self.events = []

        def prepare_exchange(self, selection):
            self.prepared.append(selection)

        def finish_exchange(self, outcome):
            self.finished.append(outcome)

        def notify(self, event):
            self.events.append(event)

    info = replace(
        SpiInfo.from_report(_identity(), 0, spi_info_report()),
        state=0,
        settings=1,
    )
    adapter = ReportAdapter(spi_info=info)
    coordinator = Coordinator()
    channel = HidSpiChannel(
        adapter,
        info,
        info.capabilities.cs_high,
        external_select_coordinator=coordinator,
    )

    result = channel.exchange(0, 2, False, False, None, b"\x9f", 1)

    assert result.data == b"\xa5"
    assert coordinator.prepared == [SpiSelectSelection(0, False, 2)]
    cleanup = channel.external_select_cleanup
    assert cleanup is not None
    cleanup.result(timeout=2)
    assert len(coordinator.finished) == 1
    outcome = coordinator.finished[0]
    assert isinstance(outcome, SpiSelectOutcome)
    assert outcome.peer_result == result
    assert outcome.error is None
    assert not outcome.not_submitted
    assert not outcome.completion_unknown
    assert outcome.attribution == "verified"
    channel.close()
    assert coordinator.events == [SpiSelectEvent.CHANNEL_CLOSE]
    channel.close()
    assert coordinator.events == [SpiSelectEvent.CHANNEL_CLOSE]


def test_spi_external_select_preparation_failure_is_not_submitted():
    class Coordinator:
        def __init__(self):
            self.outcomes = []
            self.events = []

        def prepare_exchange(self, selection):
            raise RuntimeError("selection unavailable")

        def finish_exchange(self, outcome):
            self.outcomes.append(outcome)

        def notify(self, event):
            self.events.append(event)

    info = replace(
        SpiInfo.from_report(_identity(), 0, spi_info_report()),
        state=0,
        settings=1,
    )
    adapter = ReportAdapter(spi_info=info)
    coordinator = Coordinator()
    channel = HidSpiChannel(
        adapter,
        info,
        info.capabilities.cs_high,
        external_select_coordinator=coordinator,
    )

    with pytest.raises(RuntimeError, match="selection unavailable"):
        channel.exchange(0, 0, False, False, None, b"\x9f", 1)

    cleanup = channel.external_select_cleanup
    assert cleanup is not None
    cleanup.result(timeout=2)
    assert adapter.commands == []
    assert len(coordinator.outcomes) == 1
    assert coordinator.outcomes[0].not_submitted
    assert coordinator.outcomes[0].attribution == "unverified"
    assert SpiSelectEvent.EXCHANGE_ABORT in coordinator.events


def test_spi_external_select_cleanup_does_not_withhold_exchange_result():
    class Coordinator:
        def __init__(self):
            self.started = Event()
            self.release = Event()
            self.events = []

        def prepare_exchange(self, selection):
            pass

        def finish_exchange(self, outcome):
            self.started.set()
            assert self.release.wait(timeout=2)

        def notify(self, event):
            self.events.append(event)

    info = replace(
        SpiInfo.from_report(_identity(), 0, spi_info_report()),
        state=0,
        settings=1,
    )
    adapter = ReportAdapter(spi_info=info)
    coordinator = Coordinator()
    channel = HidSpiChannel(
        adapter,
        info,
        info.capabilities.cs_high,
        external_select_coordinator=coordinator,
    )

    result = channel.exchange(0, 0, False, False, None, b"\x9f", 1)
    assert result.data == b"\xa5"
    assert coordinator.started.wait(timeout=2)
    adapter._channels.notify_lifecycle("session_change")
    assert coordinator.events == [SpiSelectEvent.SESSION_CHANGE]
    cleanup = channel.external_select_cleanup
    assert cleanup is not None and not cleanup.done()
    with pytest.raises(UnsupportedOperationError, match="cleanup is still pending"):
        channel.exchange(0, 0, False, False, None, b"\x9f", 1)
    assert adapter.commands == [0x40]

    coordinator.release.set()
    cleanup.result(timeout=2)
    channel.exchange(0, 0, False, False, None, b"\x9f", 1)
    assert adapter.commands == [0x40, 0x40]


def test_spi_external_select_cleanup_failure_fences_channel():
    class Coordinator:
        def prepare_exchange(self, selection):
            pass

        def finish_exchange(self, outcome):
            raise OSError("select release failed")

        def notify(self, event):
            pass

    info = replace(
        SpiInfo.from_report(_identity(), 0, spi_info_report()),
        state=0,
        settings=1,
    )
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(
        adapter,
        info,
        info.capabilities.cs_high,
        external_select_coordinator=Coordinator(),
    )

    channel.exchange(0, 0, False, False, None, b"\x9f", 1)
    cleanup = channel.external_select_cleanup
    assert cleanup is not None
    with pytest.raises(OSError, match="select release failed"):
        cleanup.result(timeout=2)
    with pytest.raises(TransportError, match="physical select state") as caught:
        channel.exchange(0, 0, False, False, None, b"\x9f", 1)
    assert isinstance(caught.value.__cause__, OSError)
    assert adapter.commands == [0x40]


def test_spidev_without_speed_follows_later_clock_change():
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3, settings=0)
    adapter = ReportAdapter(spi_info=info)
    first = HidSpiChannel(adapter, info, info.capabilities.cs_high, no_external_selects=True)
    second = HidSpiChannel(adapter, info, info.capabilities.cs_high, no_external_selects=True)
    first.set_clock(info.clock_hz)
    with SpiDev(first, 0) as current, SpiDev(second, 0) as configured:
        current.xfer2([0x9F])
        configured.max_speed_hz = 500_000
        second.set_clock(500_000)
        configured.xfer2([0x9F])
        current.xfer2([0x9F])
        assert current.committed_speed_hz == 500_000
    assert adapter.spi_infos[0].clock_hz == 500_000
    assert adapter.commands == [0x41, 0x40, 0x41, 0x40, 0x40]


def test_spidev_selects_current_clock_at_exchange(monkeypatch):
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3, settings=0)
    adapter = ReportAdapter(spi_info=info)
    first = HidSpiChannel(adapter, info, info.capabilities.cs_high, no_external_selects=True)
    second = HidSpiChannel(adapter, info, info.capabilities.cs_high, no_external_selects=True)
    exchange = first.exchange

    def change_clock_before_exchange(*args, **kwargs):
        second.set_clock(500_000)
        return exchange(*args, **kwargs)

    monkeypatch.setattr(first, "exchange", change_clock_before_exchange)
    with SpiDev(first, 0) as spi:
        spi.xfer2([0x9F])
        assert spi.committed_speed_hz == 500_000
    assert adapter.spi_infos[0].clock_hz == 500_000


def test_native_spi_does_not_change_unmatched_polarity_without_settings():
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=0)
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)

    with pytest.raises(UnsupportedOperationError, match="polarity"):
        channel.exchange(0, 0, False, False, 1_000_000, b"\x9f", 1)
    assert adapter.commands == []


def test_native_spi_preserves_unsupported_word_delay_sentinel():
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    info = replace(
        info,
        capabilities=replace(info.capabilities, cs_high=0),
        config_features=info.config_features & ~0x10,
        settings=0,
        word_delay_us=0xFF,
    )
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    channel.set_clock(1_000_000)
    channel.exchange(0, 0, False, False, 1_000_000, b"\x9f", 1)
    assert adapter.commands == [0x41, 0x40]
    assert adapter.spi_infos[0].word_delay_us == 0xFF


def test_native_spi_does_not_change_three_wire_for_full_duplex():
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=0)
    info = replace(info, capabilities=replace(info.capabilities, cs_high=0), settings=2)
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    with pytest.raises(UnsupportedOperationError, match="three-wire SPI requires half duplex"):
        channel.exchange(0, 0, False, False, 1_000_000, b"\x9f", 1)
    assert adapter.commands == []


def test_native_spi_does_not_disable_external_selection_implicitly():
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=0)
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, info.capabilities.cs_high, no_external_selects=True)

    with pytest.raises(UnsupportedOperationError, match="external SPI selection"):
        channel.exchange(0, 0, False, False, 1_000_000, b"\x9f", 1)
    assert adapter.commands == []


def test_native_spi_preserves_explicit_settings_across_handles():
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    other = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    settings = SpiSettings(
        cs_polarity_mask=0, three_wire=True, post_transfer_delay_us=7, word_delay_us=3
    )
    channel.set_config(settings)
    channel.set_clock(1_000_000)

    result = channel.exchange(
        0,
        0,
        False,
        False,
        1_000_000,
        b"\x9f",
        1,
        half_duplex=True,
        settings=settings,
    )
    assert result.data == b"\xa5"
    assert adapter.spi_infos[0].settings == 2
    assert adapter.spi_infos[0].post_transfer_delay_us == 7
    assert adapter.spi_infos[0].word_delay_us == 3

    other.exchange(0, 0, False, False, 1_000_000, b"\x9f", 1, half_duplex=True)
    assert adapter.spi_infos[0].settings == 2
    assert adapter.spi_infos[0].post_transfer_delay_us == 7
    assert adapter.spi_infos[0].word_delay_us == 3
    assert adapter.commands == [0x43, 0x41, 0x40, 0x40]


@pytest.mark.parametrize(("mask", "chip_select", "active_high"), [(0, 1, False), (1, 0, True)])
def test_spidev_uses_explicitly_configured_board_polarity(mask, chip_select, active_high):
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, mask, no_external_selects=True)
    assert channel.capabilities.cs_high == 2
    assert channel.board_polarity_mask == mask
    channel.set_config(SpiSettings(mask))
    channel.set_clock(1_000_000)
    with SpiDev(channel, chip_select) as spi:
        spi.cshigh = active_high
        spi.max_speed_hz = 1_000_000
        assert spi.xfer([0x9F]) == [0xA5]
    assert adapter.spi_infos[0].capabilities.cs_high == mask
    assert adapter.commands == [0x43, 0x41, 0x40]


@pytest.mark.parametrize(
    "settings, half_duplex, error",
    [
        (SpiSettings(1), True, ValueError),
        (
            SpiSettings(0, automatic_select_disabled=True),
            True,
            UnsupportedOperationError,
        ),
        (SpiSettings(0, three_wire=True), False, ValueError),
    ],
)
def test_native_spi_rejects_unsafe_settings_before_output(settings, half_duplex, error):
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    with pytest.raises(error):
        channel.exchange(
            0,
            0,
            False,
            False,
            1_000_000,
            b"\x9f",
            1,
            half_duplex=half_duplex,
            settings=settings,
        )
    assert adapter.commands == []


def test_native_spi_rejects_unadvertised_three_wire_before_output():
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    info = replace(info, config_features=info.config_features & ~0x04, settings=1)
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    with pytest.raises(UnsupportedOperationError, match="configuration"):
        channel.exchange(
            0,
            0,
            False,
            False,
            1_000_000,
            b"\x9f",
            1,
            half_duplex=True,
            settings=SpiSettings(0, three_wire=True),
        )
    assert adapter.commands == []


@pytest.mark.parametrize("observe_before_return", [False, True])
def test_native_spi_clock_info_must_preserve_requested_settings(observe_before_return):
    class SettingsChangedAdapter(ReportAdapter):
        def _read_spi_channel_feature(self, channel, *, diagnostic=False):
            report = super()._read_spi_channel_feature(channel, diagnostic=diagnostic)
            if observe_before_return:
                self._existing_channel(0x41 + 2 * channel).observe_info_report(report)
            return report

        def _write_report(self, report):
            written = super()._write_report(report)
            if self.commands[-1] == 0x41:
                self.spi_infos[0] = replace(self.spi_infos[0], settings=0)
            return written

    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = SettingsChangedAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    channel.set_config(SpiSettings(0, three_wire=True))
    with pytest.raises(TransportError, match="does not confirm"):
        channel.set_clock(1_000_000)
    assert adapter.commands == [0x43, 0x41]


def test_spi_handles_share_confirmed_channel_state():
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = ReportAdapter(spi_info=info)
    first = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    second = HidSpiChannel(adapter, info, 0, no_external_selects=True)

    first.set_config(SpiSettings(0))
    first.set_clock(1_000_000)
    first.exchange(0, 0, False, False, 1_000_000, b"\x9f", 1, settings=SpiSettings(0))
    second.exchange(0, 0, False, False, 1_000_000, b"\x9f", 1, settings=SpiSettings(0))
    assert adapter.commands == [0x43, 0x41, 0x40, 0x40]


def test_spi_ceilings_validate_current_clock_without_configuration():
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = ReportAdapter(spi_info=info)
    first = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    second = HidSpiChannel(adapter, info, 0, no_external_selects=True)

    first.set_config(SpiSettings(0))
    first.set_clock(1_000_000)
    first.exchange(0, 0, False, False, 1_000_000, b"\x9f", 1, settings=SpiSettings(0))
    second.exchange(0, 0, False, False, 2_000_000, b"\x9f", 1, settings=SpiSettings(0))
    first.exchange(0, 0, False, False, 1_000_000, b"\x9f", 1, settings=SpiSettings(0))
    assert adapter.commands == [0x43, 0x41, 0x40, 0x40, 0x40]


def test_spi_explicit_matching_speed_reuses_validated_current_clock():
    info = SpiInfo.from_report(_identity(), 0, spi_info_report())
    info = replace(
        info,
        state=0,
        capabilities=replace(info.capabilities, cs_high=0),
        settings=0,
        post_transfer_delay_us=0,
        word_delay_us=0 if info.config_features & 0x10 else 0xFF,
    )
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)

    result = channel.exchange(0, 0, False, False, info.clock_hz, b"\x9f", 1)

    assert result.clock_hz == info.clock_hz
    assert adapter.commands == [0x40]


def test_spi_rejects_invalid_exchange_before_any_preparation():
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    with pytest.raises(ValueError):
        channel.exchange(-1, 0, False, False, 1_000_000, b"\x9f", 1, settings=SpiSettings(0))
    assert adapter.commands == []


def test_spi_requires_board_safety_and_one_channel_wide_polarity():
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = ReportAdapter(spi_info=info)
    with pytest.raises(UnsupportedOperationError, match="no-external-selects"):
        HidSpiChannel(adapter, info, 0)
    HidSpiChannel(adapter, info, 0, no_external_selects=True)
    with pytest.raises(ValueError, match="conflicting"):
        HidSpiChannel(adapter, info, 1, no_external_selects=True)
    assert adapter.commands == []


def test_spi_rejects_changed_configuration_capabilities_on_new_handle():
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = ReportAdapter(spi_info=info)
    HidSpiChannel(adapter, info, 0, no_external_selects=True)
    changed = replace(info, config_features=info.config_features & ~0x04, settings=1)
    with pytest.raises(SessionMismatchError, match="capabilities changed"):
        HidSpiChannel(adapter, changed, 0, no_external_selects=True)
    assert adapter._channels._session_failed
    assert adapter.commands == []


def test_spi_rejects_changed_configuration_capabilities_during_recovery():
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=3)
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, 0, no_external_selects=True)
    adapter.spi_infos[0] = replace(info, config_features=info.config_features & ~0x04, settings=1)
    channel._transport.invalidate()
    with pytest.raises(SessionMismatchError, match="capabilities changed"):
        channel.exchange(0, 0, False, False, 1_000_000, b"\x9f", 1)
    assert adapter._channels._session_failed
    assert adapter.commands == []


def test_spi_existing_clock_does_not_skip_speed_validation():
    info = SpiInfo.from_report(_identity(), 0, spi_info_report())
    info = replace(info, state=0, clock_hz=info.capabilities.max_hz)
    adapter = ReportAdapter(spi_info=info)
    with pytest.raises(ValueError, match="clock"):
        HidSpiChannel(adapter, info, 0, no_external_selects=True).exchange(
            0, 0, False, False, 2**40, b"\x9f", 1, settings=SpiSettings(0)
        )
    assert 0x40 not in adapter.commands


_AUTHORIZATION = ChannelResetAuthorization


def _resettable_spi_channel():
    info = replace(SpiInfo.from_report(_identity(), 0, spi_info_report()), state=1, settings=0)
    adapter = ReportAdapter(spi_info=info)
    channel = HidSpiChannel(adapter, info, info.capabilities.cs_high, no_external_selects=True)
    return adapter, channel


@pytest.mark.parametrize(
    ("prepare", "authorization", "error", "message"),
    [
        (None, object(), ValueError, "authorization is required"),
        (None, _AUTHORIZATION(False, True, False), UnsupportedOperationError, "history"),
        (None, _AUTHORIZATION(True, False, False), UnsupportedOperationError, "safety"),
        ("unknown", _AUTHORIZATION(True, True, False), UnsupportedOperationError, "unknown"),
        ("resetting", _AUTHORIZATION(True, True, False), UnsupportedOperationError, "progress"),
        ("polarity", _AUTHORIZATION(True, True, True), UnsupportedOperationError, "polarity"),
        ("ready", _AUTHORIZATION(True, True, False), ValueError, "contradicts"),
        ("unconfigured", _AUTHORIZATION(True, True, True), ValueError, "contradicts"),
    ],
)
def test_spi_reset_guards_send_no_output(prepare, authorization, error, message):
    adapter, channel = _resettable_spi_channel()
    info = adapter.spi_infos[0]
    if prepare == "unknown":
        channel._transport.block("control outcome is unknown; old traffic is not excluded")
    elif prepare == "polarity":
        adapter.spi_infos[0] = replace(
            info, capabilities=replace(info.capabilities, cs_high=info.capabilities.cs_high ^ 1)
        )
    elif prepare is not None:
        state = {"resetting": 2, "ready": 0, "unconfigured": 3}[prepare]
        adapter.spi_infos[0] = replace(info, state=state)

    with pytest.raises(error, match=message):
        channel.reset(authorization)

    assert adapter.commands == []


def test_spi_reset_device_status_is_reported_without_confirmation(monkeypatch):
    adapter, channel = _resettable_spi_channel()
    adapter.reset_status = 5
    sends = []
    send = channel._transport.exchange

    def capture(make_request, **kwargs):
        sends.append(kwargs)
        return send(make_request, **kwargs)

    monkeypatch.setattr(channel._transport, "exchange", capture)

    with pytest.raises(DeviceError) as caught:
        channel.reset(_AUTHORIZATION(True, True, True))

    assert caught.value.status == 5
    assert adapter.commands == [0x42]
    assert sends[0]["recovery_reset"] is True
    assert callable(sends[0]["verify_info"])


def test_spi_reset_rejects_post_reset_info_that_contradicts_history():
    adapter, channel = _resettable_spi_channel()

    with pytest.raises(TransportError, match="does not confirm the reset") as caught:
        channel.reset(_AUTHORIZATION(True, True, False))

    assert caught.value.control_result == 0
    assert adapter.commands == [0x42]
