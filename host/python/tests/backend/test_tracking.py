# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Channel request tracking and response correlation."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from openhidbus import (
    CompletionUnknownError,
    DeviceIdentity,
    I2cCapabilities,
    I2cClock,
    I2cInfo,
    SessionMismatchError,
    SpiInfo,
    TransportError,
    UnsupportedOperationError,
)
from openhidbus.ohbp.codec import StreamHeader, fragment_message
from openhidbus.ohbp.i2c_commands import I2cTransfer
from openhidbus.ohbp.spi_commands import SpiClock, SpiExchange
from openhidbus.spi import verify_spidev_settings
from tests.backend.channel_fakes import ReportAdapter
from tests.fixtures import i2c_info_report, identity_report, spi_info_report


def _request_backend(channels):
    backend = ReportAdapter()._channels
    for report_id, (maximum, sequence) in channels.items():
        channel = backend.channel(report_id, maximum, 100)
        channel._request_state.last_sequence = sequence
    return backend


def _i2c(seq):
    return I2cTransfer(
        seq,
        0x50,
        b"\x10",
        65,
        I2cCapabilities(65, 65, 75, write_read=True),
    )


def _spi(seq):
    return SpiClock(seq, 1_000_000, 100_000, 1_000_000, 500_000)


def test_interleaved_responses_are_correlated_and_reassembled_per_channel():
    tracker = _request_backend({0x21: (75, 0), 0x41: (64, 0)})
    i2c_frames = tracker._request_start(0x21, _i2c)
    spi_frames = tracker._request_start(0x41, _spi)
    assert i2c_frames[0][0] == 0x21
    assert spi_frames[0][0] == 0x41

    i2c_message = StreamHeader(1, 0x20, 0, 1, 65, 0x50).encode() + bytes(range(65))
    i2c_response = fragment_message(0x21, i2c_message, 75)
    spi_message = StreamHeader(1, 0x41, 0, 0, 0, 0).encode() + (1_000_000).to_bytes(4, "little")
    spi_response = fragment_message(0x41, spi_message, 64)
    assert tracker._request_feed(i2c_response[0]) is None
    assert tracker._request_feed(spi_response[0]) == (0x41, (0, 1_000_000))
    report_id, result = tracker._request_feed(i2c_response[1])
    assert report_id == 0x21
    assert (result.status, result.write_count, result.read_data) == (0, 1, bytes(range(65)))


def test_sequences_wrap_and_peer_error_progress_is_preserved():
    tracker = _request_backend({0x21: (75, 0xFFFF)})
    first = tracker._request_start(0x21, _i2c)
    assert StreamHeader.decode(first[0][4:]).seq == 1
    message = StreamHeader(1, 0x20, 0x13, 1, 2, 0x50).encode() + b"\x01\x02"
    report_id, result = tracker._request_feed(fragment_message(0x21, message, 75)[0])
    assert report_id == 0x21
    assert (result.status, result.write_count, result.read_data) == (0x13, 1, b"\x01\x02")
    second = tracker._request_start(0x21, _i2c)
    assert StreamHeader.decode(second[0][4:]).seq == 2


@pytest.mark.parametrize("field", ["seq", "cmd", "target", "status", "frame"])
def test_invalid_response_blocks_only_its_channel(field):
    tracker = _request_backend({0x21: (75, 0), 0x41: (64, 0)})
    tracker._request_start(0x21, _i2c)
    tracker._request_start(0x41, _spi)
    values = {"seq": 1, "cmd": 0x20, "status": 0, "target": 0x50}
    if field != "frame":
        values[field] += 1
    header = StreamHeader(values["seq"], values["cmd"], values["status"], 1, 65, values["target"])
    frames = list(fragment_message(0x21, header.encode() + bytes(65), 75))
    if field == "frame":
        frame = bytearray(frames[0])
        frame[1] |= 0x80
        frames[0] = bytes(frame)
    with pytest.raises(CompletionUnknownError):
        for frame in frames:
            tracker._request_feed(frame)
    with pytest.raises(TransportError, match="status must be checked"):
        tracker._request_start(0x21, _i2c)
    spi_message = StreamHeader(1, 0x41, 0, 0, 0, 0).encode() + (1_000_000).to_bytes(4, "little")
    assert tracker._request_feed(fragment_message(0x41, spi_message, 64)[0]) == (
        0x41,
        (0, 1_000_000),
    )


def test_unsolicited_input_fails_channel_but_input_for_failed_channel_is_dropped():
    tracker = _request_backend({0x21: (75, 0), 0x41: (64, 0)})
    report = fragment_message(0x21, StreamHeader(1, 0x20, 0, 0, 0, 0x50).encode(), 75)[0]
    with pytest.raises(TransportError, match="unsolicited"):
        tracker._request_feed(report)
    assert tracker._request_feed(report) is None
    with pytest.raises(TransportError, match="status must be checked"):
        tracker._request_start(0x21, _i2c)
    tracker._request_start(0x41, _spi)


@pytest.mark.parametrize("report", [b"", b"\x23" + bytes(63)])
def test_unidentifiable_input_invalidates_all_channels(report):
    tracker = _request_backend({0x21: (75, 0), 0x41: (64, 0)})
    tracker._request_start(0x21, _i2c)
    tracker._request_start(0x41, _spi)
    with pytest.raises(CompletionUnknownError, match="no identifiable channel") as caught:
        tracker._request_feed(report)
    assert caught.value.affected_report_ids == (0x21, 0x41)
    for report_id, make_request in ((0x21, _i2c), (0x41, _spi)):
        with pytest.raises(TransportError, match="status must be checked"):
            tracker._request_start(report_id, make_request)


def test_unidentifiable_input_without_outstanding_request_is_transport_error():
    tracker = _request_backend({0x21: (64, 0)})
    with pytest.raises(TransportError, match="no identifiable channel") as caught:
        tracker._request_feed(b"")
    assert not isinstance(caught.value, CompletionUnknownError)


def test_interface_failure_reports_outstanding_channels():
    tracker = _request_backend({0x21: (75, 0), 0x41: (64, 0)})
    tracker._request_start(0x21, _i2c)
    assert tracker._request_fail_all() == (0x21,)
    assert tracker._request_fail_all() == ()


def test_timeout_invalidates_only_affected_channel_without_retry():
    tracker = _request_backend({0x21: (75, 0), 0x41: (64, 0)})
    tracker._request_start(0x21, _i2c)
    assert tracker._request_fail_channel(0x21) is True
    assert tracker._request_fail_channel(0x21) is False
    with pytest.raises(TransportError, match="status must be checked"):
        tracker._request_start(0x21, _i2c)
    tracker._request_start(0x41, _spi)


def test_successful_clock_requires_info_verification_before_next_request():
    tracker = _request_backend({0x21: (64, 0)})
    tracker._request_start(0x21, lambda seq: I2cClock(seq, 100_000))
    message = StreamHeader(1, 0x21, 0, 0, 0, 0).encode() + (100_000).to_bytes(4, "little")
    assert tracker._request_feed(fragment_message(0x21, message, 64)[0]) == (0x21, (0, 100_000))
    with pytest.raises(ValueError, match="INFO check"):
        tracker._request_start(0x21, lambda seq: I2cClock(seq, 100_000))

    def fail_verification():
        raise ValueError("INFO mismatch")

    with pytest.raises(ValueError, match="INFO mismatch"):
        tracker._request_confirm_info(0x21, fail_verification)
    with pytest.raises(ValueError, match="must return None"):
        tracker._request_confirm_info(0x21, lambda: False)
    with pytest.raises(ValueError, match="INFO check"):
        tracker._request_start(0x21, lambda seq: I2cClock(seq, 100_000))
    tracker._request_confirm_info(0x21, lambda: None)
    frames = tracker._request_start(0x21, lambda seq: I2cClock(seq, 100_000))
    assert StreamHeader.decode(frames[0][4:]).seq == 2


def test_failed_clock_response_does_not_require_success_info_check():
    tracker = _request_backend({0x21: (64, 0)})
    tracker._request_start(0x21, lambda seq: I2cClock(seq, 100_000))
    message = StreamHeader(1, 0x21, 1, 0, 0, 0).encode()
    assert tracker._request_feed(fragment_message(0x21, message, 64)[0]) == (0x21, (1, None))
    tracker._request_start(0x21, lambda seq: I2cClock(seq, 100_000))


def test_failed_channel_cannot_be_released_by_in_flight_info_check():
    tracker = _request_backend({0x21: (64, 0)})
    tracker._request_start(0x21, lambda seq: I2cClock(seq, 100_000))
    message = StreamHeader(1, 0x21, 0, 0, 0, 0).encode() + (100_000).to_bytes(4, "little")
    tracker._request_feed(fragment_message(0x21, message, 64)[0])

    def fail_during_verification():
        tracker._request_fail_channel(0x21)

    with pytest.raises(TransportError, match="status must be checked"):
        tracker._request_confirm_info(0x21, fail_during_verification)
    with pytest.raises(TransportError, match="status must be checked"):
        tracker._request_start(0x21, lambda seq: I2cClock(seq, 100_000))


def test_info_session_mismatch_stops_all_channels_and_reports_pending():
    tracker = _request_backend({0x21: (64, 0), 0x23: (64, 0), 0x41: (64, 0)})
    tracker._request_start(0x21, lambda seq: I2cClock(seq, 100_000))
    tracker._request_start(0x23, lambda seq: I2cClock(seq, 100_000))
    message = StreamHeader(1, 0x21, 0, 0, 0, 0).encode() + (100_000).to_bytes(4, "little")
    tracker._request_feed(fragment_message(0x21, message, 64)[0])
    identity = DeviceIdentity.from_report(identity_report())
    report = bytearray(i2c_info_report())
    report[4:6] = (identity.session_id + 1).to_bytes(2, "little")

    def verify():
        I2cInfo.from_report(identity, 0, bytes(report))

    with pytest.raises(SessionMismatchError) as caught:
        tracker._request_confirm_info(0x21, verify)
    assert caught.value.affected_report_ids == (0x23,)
    for report_id in (0x21, 0x23, 0x41):
        with pytest.raises(TransportError, match="status must be checked"):
            tracker._request_start(report_id, lambda seq: I2cClock(seq, 100_000))


def test_spi_clock_info_and_board_settings_are_checked_before_exchange():
    tracker = _request_backend({0x41: (64, 0)})
    tracker._request_start(0x41, _spi)
    message = StreamHeader(1, 0x41, 0, 0, 0, 0).encode() + (1_000_000).to_bytes(4, "little")
    tracker._request_feed(fragment_message(0x41, message, 64)[0])

    identity = DeviceIdentity.from_report(identity_report())
    report = bytearray(spi_info_report())
    report[1] = 0
    report[30] = 0
    report[31] = 0
    report[32:34] = b"\x00\x00"
    info = SpiInfo.from_report(identity, 0, bytes(report))

    def verify(expected_mask):
        if info.state != 0 or info.clock_hz != 1_000_000:
            raise ValueError("SPI channel is not ready at the committed clock")
        verify_spidev_settings(info, expected_mask)

    with pytest.raises(UnsupportedOperationError):
        tracker._request_confirm_info(0x41, lambda: verify(0))
    with pytest.raises(ValueError, match="INFO check"):
        tracker._request_start(0x41, _spi)
    tracker._request_confirm_info(0x41, lambda: verify(2))
    frames = tracker._request_start(
        0x41,
        lambda seq: SpiExchange(seq, 0, 0, False, False, False, b"\x9f", 1, info.capabilities),
    )
    assert StreamHeader.decode(frames[0][4:]).cmd == 0x40


def test_only_one_request_can_reserve_a_channel_concurrently():
    tracker = _request_backend({0x21: (64, 0)})
    barrier = Barrier(2)

    def start():
        barrier.wait()
        try:
            return tracker._request_start(0x21, lambda seq: I2cClock(seq, 100_000))
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: start(), range(2)))
    assert sum(result is not None for result in results) == 1


def test_invalid_channel_is_rejected():
    channels = {0x20: (64, 0)}
    with pytest.raises(ValueError):
        _request_backend(channels)
