# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
# Copyright (c) 2027 Ji Dong

import struct
from dataclasses import replace

import pytest

from openhidbus import SessionMismatchError
from openhidbus.ohbp._adapter import DeviceIdentity
from openhidbus.ohbp.i2c_info import I2cInfo
from tests.fixtures import IDENTITY, i2c_info_report, identity_report


def report():
    return bytearray(i2c_info_report())


def identity():
    return DeviceIdentity.from_report(identity_report())


def test_i2c_info_and_capabilities():
    info = I2cInfo.from_report(identity(), 0, bytes(report()))
    assert info.ten_bit
    assert info.capabilities.write_read and info.capabilities.probe
    assert info.capabilities.count_prefixed_read
    assert info.capabilities.read_direction_probe
    assert (info.clock_hz, info.operation_ms, info.session_id) == (100000, 100, 42)
    assert vars(info.statistics) == dict(
        controls=1, faults=2, transactions=3, tx_bytes=4, rx_bytes=5, discards=6
    )


@pytest.mark.parametrize(
    "offset,value",
    [
        (0, 0x22),
        (1, 0x80),
        (2, 0x20),
        (3, 0),
        (38, 1),
    ],
)
def test_invalid_info_fields_are_rejected(offset, value):
    data = report()
    data[offset] = value
    with pytest.raises(ValueError):
        I2cInfo.from_report(identity(), 0, bytes(data))


def test_limits_session_timing_and_identity_counts_checked():
    for offset, fmt, value in [
        (4, "<H", 0),
        (6, "<H", 13),
        (8, "<I", 0),
        (18, "<H", 0),
    ]:
        data = report()
        struct.pack_into(fmt, data, offset, value)
        with pytest.raises(ValueError):
            I2cInfo.from_report(identity(), 0, bytes(data))
    with pytest.raises(ValueError):
        I2cInfo.from_report(identity(), 1, bytes(report()))


def test_i2c_info_rejects_different_identity_session():
    other_session = replace(identity(), session_id=IDENTITY["session_id"] + 1)
    with pytest.raises(SessionMismatchError, match="session"):
        I2cInfo.from_report(other_session, 0, bytes(report()))


def test_combined_timing_checked_at_exact_boundary():
    data = report()
    # 7-bit combined max transfer: 9*(32+32+2)+3 = 597 bit times.
    data[2] = 0x02
    struct.pack_into("<I", data, 8, 597000)
    struct.pack_into("<H", data, 16, 0)
    struct.pack_into("<H", data, 18, 1)
    assert I2cInfo.from_report(identity(), 0, bytes(data)).operation_ms == 1
    struct.pack_into("<I", data, 8, 596999)
    with pytest.raises(ValueError):
        I2cInfo.from_report(identity(), 0, bytes(data))


def test_counted_and_probe_timing_limits_are_checked():
    data = report()
    data[2] = 0x18
    struct.pack_into("<I", data, 8, 1000)
    struct.pack_into("<H", data, 18, 1)
    with pytest.raises(ValueError):
        I2cInfo.from_report(identity(), 0, bytes(data))

    data = report()
    data[2] = 0x08
    struct.pack_into("<H", data, 14, 1)
    with pytest.raises(ValueError):
        I2cInfo.from_report(identity(), 0, bytes(data))
