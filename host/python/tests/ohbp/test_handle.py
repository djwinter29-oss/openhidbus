# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2027 Ji Dong

"""OHBP derives report mappings and exposes decoded Feature information."""

from dataclasses import replace

import pytest

from openhidbus.errors import NotFoundError, SessionMismatchError, UnsupportedOperationError
from openhidbus.ohbp import AdapterHandle, DeviceIdentity
from tests.backend.channel_fakes import ReportAdapter
from tests.fixtures import i2c_info_report, identity_report, spi_info_report


class ReportHandle(AdapterHandle):
    def __init__(self, identity=None):
        super().__init__(identity or DeviceIdentity.from_report(identity_report()))
        self.reads = []
        self.writes = []
        self.exchanges = []
        self.failure = None
        self.reports = {
            0x01: identity_report(),
            0x02: b"\x02\x01" + bytes(62),
            0x20: i2c_info_report(),
            0x40: spi_info_report(),
        }

    def _read_feature(self, report_id, *, diagnostic=False):
        self.reads.append((report_id, diagnostic))
        return self.reports.get(report_id, bytes((report_id,)) + bytes(63))

    def _write_feature(self, report_id, payload):
        self.writes.append((report_id, payload))
        return len(payload) + 1

    def _exchange_stream(self, report_id, command_stream):
        self.exchanges.append((report_id, command_stream))
        return b"response"

    def close(self, *, native_wait_timeout=None):
        pass

    def _channel(self, report_id, max_message_size, operation_ms):
        raise UnsupportedOperationError("test handle has no channel Output")

    def _existing_channel(self, report_id):
        return None

    def _fail_identity(self, error):
        self.failure = error


def test_typed_feature_reads_decode_identity_status_and_channel_info():
    handle = ReportHandle()
    assert handle.read_identity() == handle.identity
    assert handle.read_system_status().name == "REBOOTING"
    assert handle.read_i2c_info(0).clock_hz == 100_000
    assert handle.read_spi_info(0).clock_hz == 1_000_000


def test_identity_routes_advertised_feature_and_data_reports():
    handle = ReportHandle()
    assert handle.read_adapter_feature()[0] == 0x01
    assert handle.read_i2c_channel_feature(0, diagnostic=True)[0] == 0x20
    assert handle.read_spi_channel_feature(0)[0] == 0x40
    assert handle.send_i2c_channel(0, b"i2c") == b"response"
    assert handle.send_spi_channel(0, b"spi") == b"response"
    assert handle.reads == [(0x01, False), (0x20, True), (0x40, False)]
    assert handle.exchanges == [(0x21, b"i2c"), (0x41, b"spi")]
    with pytest.raises(NotFoundError):
        handle.read_i2c_channel_feature(handle.identity.i2c_count)


@pytest.mark.parametrize("command", [0x00, 0x7F])
def test_invalid_adapter_feature_commands_are_rejected_before_writing(command):
    handle = ReportHandle()
    payload = bytes((command,)) + bytes(62)
    with pytest.raises(ValueError, match="System Reset"):
        handle.write_adapter_feature(payload)
    assert handle.writes == []


def test_valid_adapter_feature_command_reaches_the_write_policy():
    handle = ReportHandle()
    payload = b"\x01" + bytes(62)
    assert handle.write_adapter_feature(payload) == 64
    assert handle.writes == [(0x02, payload)]


@pytest.mark.parametrize("payload", [bytearray(63), b"short"])
def test_invalid_adapter_feature_payload_sends_nothing(payload):
    handle = ReportHandle()
    with pytest.raises(ValueError, match="63 bytes"):
        handle.write_adapter_feature(payload)
    assert handle.writes == []


@pytest.mark.parametrize("counts", [(17, 1), (0, 0), (True, 1)])
def test_invalid_identity_cannot_define_report_mapping(counts):
    identity = replace(
        DeviceIdentity.from_report(identity_report()), i2c_count=counts[0], spi_count=counts[1]
    )
    with pytest.raises(ValueError, match="Identity"):
        ReportHandle(identity)


@pytest.mark.parametrize("kind", ["identity", "i2c", "spi"])
def test_typed_reads_fence_changed_sessions_without_adopting_them(kind):
    handle = ReportHandle()
    report_id, offset = {"identity": (0x01, 6), "i2c": (0x20, 4), "spi": (0x40, 4)}[kind]
    report = bytearray(handle.reports[report_id])
    report[offset : offset + 2] = (handle.identity.session_id + 1).to_bytes(2, "little")
    handle.reports[report_id] = bytes(report)
    read = {
        "identity": handle.read_identity,
        "i2c": lambda: handle.read_i2c_info(0),
        "spi": lambda: handle.read_spi_info(0),
    }[kind]
    with pytest.raises(SessionMismatchError) as caught:
        read()
    assert handle.failure is caught.value
    assert handle.identity.session_id == DeviceIdentity.from_report(identity_report()).session_id
    assert handle.writes == handle.exchanges == []


def test_typed_info_reads_are_fresh_and_do_not_scan_other_channels():
    handle = ReportHandle()
    assert handle.read_i2c_info(0).clock_hz == 100_000
    report = bytearray(handle.reports[0x20])
    report[8:12] = (400_000).to_bytes(4, "little")
    handle.reports[0x20] = bytes(report)
    assert handle.read_i2c_info(0).clock_hz == 400_000
    assert handle.reads == [(0x20, False), (0x20, False)]


def test_invalid_identity_decode_fences_the_handle_and_preserves_the_error():
    handle = ReportHandle()
    report = bytearray(handle.reports[0x01])
    report[1] = 0
    handle.reports[0x01] = bytes(report)
    with pytest.raises(ValueError, match="signature") as caught:
        handle.read_identity()
    assert isinstance(handle.failure, SessionMismatchError)
    assert handle.failure.__cause__ is caught.value
    assert handle.writes == handle.exchanges == []


@pytest.mark.parametrize("bus", ["i2c", "spi"])
def test_opened_handle_provides_protocol_channels_and_correlated_transfers(bus):
    identity = DeviceIdentity.from_report(identity_report())
    if bus == "i2c":
        from openhidbus.ohbp import I2cInfo

        info = I2cInfo.from_report(identity, 0, i2c_info_report())
        adapter = ReportAdapter(i2c_info=info)
        channel = adapter.open_i2c_channel(0)
        assert channel.transfer(0x50, b"\x10", 1) == b"\x00"
    else:
        from openhidbus.ohbp import SpiInfo

        info = replace(SpiInfo.from_report(identity, 0, spi_info_report()), state=0, settings=0)
        adapter = ReportAdapter(spi_info=info)
        channel = adapter.open_spi_channel(0, info.capabilities.cs_high, no_external_selects=True)
        result = channel.exchange(0, 0, False, False, None, b"\x10", 1)
        assert result.data == b"\xa5"
    assert type(channel).__module__ == f"openhidbus.ohbp.{bus}_host_channel"
    channel.close()


def test_handle_spi_open_requires_board_safety_before_reading_info():
    handle = ReportHandle()
    with pytest.raises(UnsupportedOperationError, match="no-external-selects"):
        handle.open_spi_channel(0, 0)
    assert handle.reads == handle.writes == handle.exchanges == []
