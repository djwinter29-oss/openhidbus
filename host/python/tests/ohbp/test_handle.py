# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2027 Ji Dong

"""OHBP routes supplied report mappings and leaves adapter contents opaque."""

import pytest

from openhidbus.errors import NotFoundError
from openhidbus.ohbp import AdapterHandle


class ReportHandle(AdapterHandle):
    def __init__(self, i2c_reports=((0x26, 0x39),), spi_reports=((0x40, 0x41),)):
        super().__init__(i2c_reports, spi_reports)
        self.reads = []
        self.writes = []
        self.exchanges = []

    def _read_feature(self, report_id, *, diagnostic=False):
        self.reads.append((report_id, diagnostic))
        return bytes((report_id,)) + bytes(63)

    def _write_feature(self, report_id, payload):
        self.writes.append((report_id, payload))
        return len(payload) + 1

    def _exchange_stream(self, report_id, command_stream):
        self.exchanges.append((report_id, command_stream))
        return b"response"

    def close(self, *, native_wait_timeout=None):
        pass


def test_supplied_mapping_routes_feature_and_data_reports_without_identity():
    handle = ReportHandle()
    assert handle.read_adapter_feature()[0] == 0x01
    assert handle.read_i2c_channel_feature(0, diagnostic=True)[0] == 0x26
    assert handle.read_spi_channel_feature(0)[0] == 0x40
    assert handle.send_i2c_channel(0, b"i2c") == b"response"
    assert handle.send_spi_channel(0, b"spi") == b"response"
    assert handle.reads == [(0x01, False), (0x26, True), (0x40, False)]
    assert handle.exchanges == [(0x39, b"i2c"), (0x41, b"spi")]
    with pytest.raises(NotFoundError):
        handle.read_i2c_channel_feature(1)


@pytest.mark.parametrize("command", [0x00, 0x7F])
def test_adapter_feature_write_does_not_interpret_commands(command):
    handle = ReportHandle()
    payload = bytes((command,)) + bytes(62)
    assert handle.write_adapter_feature(payload) == 64
    assert handle.writes == [(0x02, payload)]


@pytest.mark.parametrize("payload", [bytearray(63), b"short"])
def test_invalid_adapter_feature_payload_sends_nothing(payload):
    handle = ReportHandle()
    with pytest.raises(ValueError, match="63 bytes"):
        handle.write_adapter_feature(payload)
    assert handle.writes == []


@pytest.mark.parametrize("reports", [((0x01, 0x21),), ((0x20, 0x20),), ((True, 0x21),)])
def test_conflicting_or_invalid_report_mapping_is_rejected(reports):
    with pytest.raises(ValueError, match="mapping"):
        ReportHandle(i2c_reports=reports)
