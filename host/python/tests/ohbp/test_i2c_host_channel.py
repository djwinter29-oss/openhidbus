# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
# Copyright (c) 2027 Ji Dong

"""I²C host channel behavior with a report-level fake HID endpoint."""

from dataclasses import replace

import pytest

from openhidbus import ChannelResetAuthorization
from openhidbus.errors import (
    CompletionUnknownError,
    DeviceError,
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
)
from openhidbus.i2c import SMBus
from openhidbus.ohbp._frame import fragment_message
from openhidbus.ohbp._stream import StreamHeader
from openhidbus.ohbp._transport import HidChannels
from openhidbus.ohbp.i2c_address import I2cAddress
from openhidbus.ohbp.i2c_channel import HidI2cChannel, open_i2c_channel
from openhidbus.ohbp.i2c_info import I2cInfo
from tests.backend.channel_fakes import ReportAdapter, _identity
from tests.fixtures import (
    i2c_info_report,
)


@pytest.mark.parametrize("state,rate", [(3, None), (0, 400_000)])
def test_i2c_transfer_never_prepares_clock_implicitly(state, rate):
    info = replace(I2cInfo.from_report(_identity(), 0, i2c_info_report()), state=state)
    adapter = ReportAdapter(i2c_info=info)
    channel = HidI2cChannel(adapter, info, rate_hz=None)
    with pytest.raises(UnsupportedOperationError):
        channel.transfer(0x50, b"\x10", 0, rate_hz=rate)
    assert adapter.commands == []


def test_i2c_channel_reads_through_named_adapter_operation():
    class CaptureAdapter(ReportAdapter):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.named_reads = []

        def _read_i2c_channel_feature(self, channel, *, diagnostic=False):
            self.named_reads.append((channel, diagnostic))
            return super()._read_i2c_channel_feature(channel, diagnostic=diagnostic)

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = CaptureAdapter(i2c_info=info)
    open_i2c_channel(adapter, 0, rate_hz=100_000)
    adapter.get_i2c_info(0, diagnostic=True)
    assert adapter.named_reads == [(0, False), (0, True)]


def test_i2c_explicit_clock_then_single_transfer():
    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ReportAdapter(i2c_info=info)
    channel = HidI2cChannel(adapter, info, rate_hz=100_000)
    channel.set_clock(100_000)
    result = channel.transfer(0x50, b"\x10", 0)

    assert result == b""
    assert adapter.commands == [0x21, 0x20]
    assert adapter.i2c_infos[0].state == 0
    assert adapter.i2c_infos[0].clock_hz == 100_000
    assert not adapter._channels._session_failed


def test_native_i2c_explicit_address_mode_changes_wire_target():
    class AddressAdapter(ReportAdapter):
        targets = []

        def _write_report(self, report):
            request = StreamHeader.decode(report[4 : 4 + report[3]])
            if request.cmd == 0x20:
                self.targets.append(request.target)
            return super()._write_report(report)

    report = bytearray(i2c_info_report())
    report[2] |= 1
    info = I2cInfo.from_report(_identity(), 0, bytes(report))
    adapter = AddressAdapter(i2c_info=info)
    channel = HidI2cChannel(adapter, info, rate_hz=100_000)

    channel.set_clock(100_000)
    for address in (0x50, I2cAddress.seven_bit(0x50), I2cAddress.ten_bit(0x50)):
        assert channel.transfer(address, b"\x10", 0) == b""

    assert adapter.targets == [0x0050, 0x0050, 0x8050]


def test_native_i2c_ten_bit_limits_are_checked_before_clock_preparation():
    report = bytearray(i2c_info_report())
    report[2] &= ~1
    info = I2cInfo.from_report(_identity(), 0, bytes(report))
    adapter = ReportAdapter(i2c_info=info)
    channel = HidI2cChannel(adapter, info, rate_hz=100_000)

    with pytest.raises(UnsupportedOperationError, match="ten-bit"):
        channel.transfer(I2cAddress.ten_bit(0x50), b"\x10", 0)
    with pytest.raises(ValueError, match="seven-bit"):
        channel.probe_read(I2cAddress.ten_bit(0x50))
    with pytest.raises(ValueError, match="0x3ff"):
        I2cAddress.ten_bit(0x400)

    assert adapter.commands == []


def test_native_i2c_rejects_fragmented_output_before_preparation():
    original = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    capabilities = replace(original.capabilities, max_write=65, max_message_size=75)
    info = replace(original, capabilities=capabilities)
    adapter = ReportAdapter(i2c_info=info)
    channel = HidI2cChannel(adapter, info, rate_hz=100_000)

    with pytest.raises(UnsupportedOperationError, match="fragmented Output"):
        channel.transfer(0x50, bytes(info.capabilities.max_write), 0)

    assert adapter.commands == []


def test_native_i2c_per_operation_rate_validates_explicit_configuration():
    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ReportAdapter(i2c_info=info)
    channel = open_i2c_channel(adapter, 0, rate_hz=100_000)

    with pytest.raises(ValueError, match="I2C rate"):
        channel.probe_write(0x50, rate_hz=0)
    assert adapter.commands == []

    channel.set_clock(400_000)
    result = channel.transfer_result(0x50, b"\x10", 1, rate_hz=400_000)
    assert (result.status, result.write_count, result.read_data) == (0, 1, b"\x00")
    assert adapter.i2c_infos[0].clock_hz == 400_000
    with pytest.raises(UnsupportedOperationError, match="rate does not match"):
        channel.transfer(0x50, b"\x10", 0)
    channel.set_clock(100_000)
    assert channel.transfer(0x50, b"\x10", 0) == b""
    assert adapter.i2c_infos[0].clock_hz == 100_000
    assert adapter.commands == [0x21, 0x20, 0x21, 0x20]


def test_i2c_channel_without_rate_uses_reported_clock():
    info = replace(I2cInfo.from_report(_identity(), 0, i2c_info_report()), state=3)
    adapter = ReportAdapter(i2c_info=info)
    channel = open_i2c_channel(adapter, 0)
    channel.set_clock(info.clock_hz)
    channel.transfer(0x50, b"\x10", 0)
    assert adapter.commands == [0x21, 0x20]
    assert adapter.i2c_infos[0].clock_hz == info.clock_hz


def test_i2c_ready_channel_without_rate_does_not_send_clock():
    info = replace(I2cInfo.from_report(_identity(), 0, i2c_info_report()), state=0)
    adapter = ReportAdapter(i2c_info=info)
    adapter._channels = HidChannels(
        adapter,
        supports_output_input_initiation_ordering=True,
        supports_clean_traffic_boundary=True,
    )

    open_i2c_channel(adapter, 0).transfer(0x50, b"\x10", 0)

    assert adapter.commands == [0x20]
    assert adapter.i2c_infos[0].clock_hz == info.clock_hz


def test_i2c_resettable_channel_exposes_state_without_output():
    state = 1
    info = replace(I2cInfo.from_report(_identity(), 0, i2c_info_report()), state=state)
    adapter = ReportAdapter(i2c_info=info)
    channel = open_i2c_channel(adapter, 0)

    with pytest.raises(TransportError, match="recovery is unresolved"):
        channel.transfer(0x50, b"\x10", 0)

    assert adapter.commands == []


@pytest.mark.parametrize("state", [2])
def test_i2c_resetting_channel_is_not_opened(state):
    info = replace(I2cInfo.from_report(_identity(), 0, i2c_info_report()), state=state)
    adapter = ReportAdapter(i2c_info=info)

    with pytest.raises(UnsupportedOperationError) as caught:
        open_i2c_channel(adapter, 0)

    assert caught.value.channel_info.state == state
    assert adapter.commands == []


def test_i2c_authorized_reset_verifies_post_reset_info():
    info = replace(I2cInfo.from_report(_identity(), 0, i2c_info_report()), state=1)
    adapter = ReportAdapter(i2c_info=info)
    channel = open_i2c_channel(adapter, 0)

    result = channel.reset(ChannelResetAuthorization(True, True, clock_was_set=True))

    assert result.status == 0
    assert result.channel_info.state == 0
    assert adapter.commands == [0x22]
    assert not adapter._channels._unresolved_channel_recovery


def test_i2c_channel_without_rate_follows_later_clock_change():
    info = replace(I2cInfo.from_report(_identity(), 0, i2c_info_report()), state=3)
    adapter = ReportAdapter(i2c_info=info)
    current = open_i2c_channel(adapter, 0)
    configured = open_i2c_channel(adapter, 0, rate_hz=400_000)
    current.set_clock(info.clock_hz)
    current.transfer(0x50, b"\x10", 0)
    configured.set_clock(400_000)
    configured.transfer(0x50, b"\x20", 0)
    current.transfer(0x50, b"\x30", 0)
    assert adapter.i2c_infos[0].clock_hz == 400_000
    assert adapter.commands == [0x21, 0x20, 0x21, 0x20, 0x20]


def test_standalone_i2c_clock_is_verified_but_does_not_reserve_handle_rate():
    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ReportAdapter(i2c_info=info)
    channel = HidI2cChannel(adapter, info, rate_hz=100_000)

    result = channel.set_clock(400_000)
    assert result.status == 0
    assert result.accepted_rate_hz == 400_000
    assert result.info == adapter.i2c_infos[0]
    assert adapter.commands == [0x21]
    assert adapter.i2c_infos[0].clock_hz == 400_000
    assert adapter.feature_reads == [0x20, 0x20]

    channel.set_clock(400_000)
    assert adapter.commands == [0x21, 0x21]

    with pytest.raises(UnsupportedOperationError, match="rate does not match"):
        channel.transfer(0x50, b"\x10", 0)
    channel.set_clock(100_000)
    channel.transfer(0x50, b"\x10", 0)
    assert adapter.commands == [0x21, 0x21, 0x21, 0x20]
    assert adapter.i2c_infos[0].clock_hz == 100_000


def test_standalone_i2c_clock_rejects_invalid_rate_without_output():
    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ReportAdapter(i2c_info=info)
    channel = HidI2cChannel(adapter, info, rate_hz=100_000)
    with pytest.raises(ValueError):
        channel.set_clock(0)
    assert adapter.commands == []


def test_standalone_i2c_clock_preserves_result_when_info_check_fails():
    class FailedInfoAdapter(ReportAdapter):
        fail_info = True

        def feature_report(self, report_id):
            if self.fail_info and self.commands:
                raise OSError("INFO unavailable")
            return super().feature_report(report_id)

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = FailedInfoAdapter(i2c_info=info)
    channel = HidI2cChannel(adapter, info, rate_hz=400_000)
    with pytest.raises(OSError, match="INFO unavailable") as caught:
        channel.set_clock(400_000)
    assert caught.value.control_result == (0, 400_000)
    assert adapter.commands == [0x21]
    adapter.fail_info = False
    channel.transfer(0x50, b"\x10", 0)
    assert adapter.commands == [0x21, 0x20]


@pytest.mark.parametrize("rate_hz", [None, 100_000])
def test_standalone_i2c_unknown_clock_outcome_blocks_reuse(rate_hz):
    class MalformedClockAdapter(ReportAdapter):
        def _write_report(self, report):
            written = super()._write_report(report)
            malformed = bytearray(self.responses[0])
            malformed[1] |= 0x80
            self.responses[0] = bytes(malformed)
            return written

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = MalformedClockAdapter(i2c_info=info)
    channel = HidI2cChannel(adapter, info, rate_hz=rate_hz)
    with pytest.raises(CompletionUnknownError):
        channel.set_clock(400_000)
    with pytest.raises(UnsupportedOperationError, match="control outcome is unknown"):
        channel.set_clock(400_000)
    with pytest.raises(UnsupportedOperationError, match="control outcome is unknown"):
        channel.transfer(0x50, b"\x10", 0)
    assert adapter.commands == [0x21]


def test_native_i2c_empty_transfer_is_not_a_probe():
    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ReportAdapter(i2c_info=info)
    channel = HidI2cChannel(adapter, info, rate_hz=100_000)
    with pytest.raises(ValueError, match="empty"):
        channel.transfer(0x50, b"", 0)
    assert adapter.commands == []


@pytest.mark.parametrize("native", [False, True, "stream"])
def test_counted_api_uses_counted_wire_request(native):
    class CountedAdapter(ReportAdapter):
        def __init__(self, info):
            super().__init__(i2c_info=info)
            self.reports = []

        def _write_report(self, report):
            self.reports.append(report)
            request = StreamHeader.decode(report[4 : 4 + report[3]])
            response = (
                StreamHeader(
                    request.seq, request.cmd, 0, request.write_count, 3, request.target
                ).encode()
                + b"\x02\x34\x56"
            )
            self.responses.extend(fragment_message(report[0], response, 64))
            return len(report)

    original = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    info = replace(
        original,
        state=0,
        capabilities=replace(original.capabilities, count_prefixed_read=True),
    )
    adapter = CountedAdapter(info)
    channel = HidI2cChannel(adapter, info, rate_hz=None)
    if native == "stream":
        assert adapter.send(0, 0x20, b"\x10\x02\xaa\xbb", 0xFFFF, target=0x50) == b"\x02\x34\x56"
    elif native:
        result = channel.read_counted(0x50, b"\x10\x02\xaa\xbb")
        assert (result.write_count, result.read_data) == (4, b"\x02\x34\x56")
    else:
        with SMBus(channel) as bus:
            assert bus.block_process_call(0x50, 0x10, [0xAA, 0xBB]) == [0x34, 0x56]
    assert len(adapter.reports) == 1
    report = adapter.reports[0]
    request = StreamHeader.decode(report[4 : 4 + report[3]])
    assert (request.cmd, request.write_count, request.read_count, request.target) == (
        0x20,
        4,
        0xFFFF,
        0x50,
    )
    assert report[14:18] == b"\x10\x02\xaa\xbb"


def test_native_i2c_write_probe_is_explicit_and_capability_checked():
    class CaptureAdapter(ReportAdapter):
        def __init__(self, info):
            super().__init__(i2c_info=info)
            self.reports = []

        def _write_report(self, report):
            self.reports.append(report)
            return super()._write_report(report)

    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = CaptureAdapter(info)
    channel = HidI2cChannel(adapter, info, rate_hz=100_000)
    channel.set_clock(100_000)
    result = channel.probe_write(0x50)
    assert result.status == result.write_count == 0
    assert result.read_data == b""
    assert adapter.commands == [0x21, 0x20]
    request = StreamHeader.decode(adapter.reports[-1][4:])
    assert (request.cmd, request.write_count, request.read_count, request.target) == (
        0x20,
        0,
        0,
        0x50,
    )

    unsupported = replace(info, capabilities=replace(info.capabilities, probe=False))
    other = ReportAdapter(i2c_info=unsupported)
    with pytest.raises(UnsupportedOperationError, match="probe"):
        HidI2cChannel(other, unsupported, rate_hz=100_000).probe_write(0x50)
    assert other.commands == []


def test_i2c_handles_share_confirmed_channel_state():
    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ReportAdapter(i2c_info=info)
    first = HidI2cChannel(adapter, info, rate_hz=100_000)
    second = HidI2cChannel(adapter, info, rate_hz=100_000)

    first.set_clock(100_000)
    assert first.transfer(0x50, b"\x10", 0) == b""
    assert second.transfer(0x50, b"\x20", 0) == b""
    assert adapter.commands == [0x21, 0x20, 0x20]


def test_i2c_rejects_changed_address_capability_on_new_handle():
    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ReportAdapter(i2c_info=info)
    HidI2cChannel(adapter, info, rate_hz=100_000)
    with pytest.raises(SessionMismatchError, match="capabilities changed"):
        HidI2cChannel(
            adapter,
            replace(info, capabilities=replace(info.capabilities, ten_bit=not info.ten_bit)),
            rate_hz=100_000,
        )
    assert adapter._channels._session_failed
    assert adapter.commands == []


def test_i2c_rejects_changed_stretch_limit_during_recovery():
    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ReportAdapter(i2c_info=info)
    channel = HidI2cChannel(adapter, info, rate_hz=100_000)
    adapter.i2c_infos[0] = replace(info, stretch_ms=info.stretch_ms - 1)
    channel._transport.invalidate()
    with pytest.raises(SessionMismatchError, match="capabilities changed"):
        channel.transfer(0x50, b"\x10", 0)
    assert adapter._channels._session_failed
    assert adapter.commands == []


def test_i2c_handles_validate_their_own_rate_without_preparing():
    info = replace(I2cInfo.from_report(_identity(), 0, i2c_info_report()), state=0)
    adapter = ReportAdapter(i2c_info=info)
    first = HidI2cChannel(adapter, info, rate_hz=100_000)
    second = HidI2cChannel(adapter, info, rate_hz=400_000)

    first.transfer(0x50, b"\x10", 0)
    with pytest.raises(UnsupportedOperationError, match="rate does not match"):
        second.transfer(0x50, b"\x20", 0)
    second.set_clock(400_000)
    second.transfer(0x50, b"\x20", 0)
    with pytest.raises(UnsupportedOperationError, match="rate does not match"):
        first.transfer(0x50, b"\x30", 0)
    first.set_clock(100_000)
    first.transfer(0x50, b"\x30", 0)
    assert adapter.commands == [0x20, 0x21, 0x20, 0x21, 0x20]
    assert adapter.i2c_infos[0].clock_hz == 100_000


def test_i2c_explicit_matching_rate_reuses_validated_current_clock():
    info = replace(I2cInfo.from_report(_identity(), 0, i2c_info_report()), state=0)
    adapter = ReportAdapter(i2c_info=info)
    channel = open_i2c_channel(adapter, 0, rate_hz=info.clock_hz)

    assert channel.transfer(0x50, b"\x10", 0, rate_hz=info.clock_hz) == b""
    assert adapter.commands == [0x20]
    assert adapter.feature_reads == [0x20, 0x20]


def test_i2c_matching_rate_is_reused_after_a_fresh_info_observation():
    info = replace(I2cInfo.from_report(_identity(), 0, i2c_info_report()), state=0)
    adapter = ReportAdapter(i2c_info=info)
    channel = open_i2c_channel(adapter, 0, rate_hz=100_000)
    adapter.i2c_infos[0] = replace(info, clock_hz=100_000)
    channel.read_info()

    channel.transfer(0x50, b"\x10", 0)
    assert adapter.commands == [0x20]


def test_conflicting_i2c_session_snapshot_fails_the_shared_session():
    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ReportAdapter(i2c_info=info)
    first = HidI2cChannel(adapter, info, rate_hz=100_000)
    with pytest.raises(SessionMismatchError):
        HidI2cChannel(adapter, replace(info, session_id=info.session_id + 1), rate_hz=100_000)
    with pytest.raises(SessionMismatchError):
        first.transfer(0x50, b"\x10", 0)
    assert adapter.commands == []


def test_i2c_invalid_transfer_does_not_prepare_clock():
    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ReportAdapter(i2c_info=info)
    channel = HidI2cChannel(adapter, info, rate_hz=100_000)
    with pytest.raises(ValueError):
        channel.transfer(-1, b"", 1)
    assert adapter.commands == []


@pytest.mark.parametrize("rate", [0, 1_000_001, True])
def test_i2c_rejects_invalid_handle_rate_before_output(rate):
    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ReportAdapter(i2c_info=info)
    with pytest.raises(ValueError, match="I2C rate"):
        HidI2cChannel(adapter, info, rate_hz=rate)
    assert adapter.commands == []


_AUTHORIZATION = ChannelResetAuthorization


def _resettable_i2c_channel(state=1):
    info = replace(I2cInfo.from_report(_identity(), 0, i2c_info_report()), state=state)
    adapter = ReportAdapter(i2c_info=info)
    return adapter, open_i2c_channel(adapter, 0)


@pytest.mark.parametrize(
    ("prepare", "authorization", "error", "message"),
    [
        (None, object(), ValueError, "authorization is required"),
        (None, _AUTHORIZATION(False, True, False), UnsupportedOperationError, "history"),
        (None, _AUTHORIZATION(True, False, False), UnsupportedOperationError, "safety"),
        ("unknown", _AUTHORIZATION(True, True, False), UnsupportedOperationError, "unknown"),
        ("resetting", _AUTHORIZATION(True, True, False), UnsupportedOperationError, "progress"),
        ("ready", _AUTHORIZATION(True, True, False), ValueError, "contradicts"),
        ("unconfigured", _AUTHORIZATION(True, True, True), ValueError, "contradicts"),
    ],
)
def test_i2c_reset_guards_send_no_output(prepare, authorization, error, message):
    adapter, channel = _resettable_i2c_channel()
    if prepare == "unknown":
        channel._transport.block("control outcome is unknown; old traffic is not excluded")
    elif prepare is not None:
        state = {"resetting": 2, "ready": 0, "unconfigured": 3}[prepare]
        adapter.i2c_infos[0] = replace(adapter.i2c_infos[0], state=state)

    with pytest.raises(error, match=message):
        channel.reset(authorization)

    assert adapter.commands == []


def test_i2c_reset_device_status_is_reported_without_confirmation(monkeypatch):
    adapter, channel = _resettable_i2c_channel()
    adapter.reset_status = 5
    sends = []
    send = channel._transport.exchange

    def capture(make_request, **kwargs):
        sends.append(kwargs)
        return send(make_request, **kwargs)

    monkeypatch.setattr(channel._transport, "exchange", capture)

    with pytest.raises(DeviceError) as caught:
        channel.reset(ChannelResetAuthorization(True, True, clock_was_set=True))

    assert caught.value.status == 5
    assert adapter.commands == [0x22]
    assert sends[0]["recovery_reset"] is True
    assert callable(sends[0]["verify_info"])


def test_i2c_reset_rejects_post_reset_info_that_contradicts_history():
    adapter, channel = _resettable_i2c_channel()

    with pytest.raises(TransportError, match="does not confirm the reset") as caught:
        channel.reset(ChannelResetAuthorization(True, True, clock_was_set=False))

    assert caught.value.control_result == 0
    assert adapter.commands == [0x22]
