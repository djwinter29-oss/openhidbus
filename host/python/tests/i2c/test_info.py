import struct

import pytest

from openhidbus.i2c.info import I2cInfo
from openhidbus.protocol.identity import DeviceIdentity


def report():
    result = bytearray(64)
    result[:4] = bytes([0x20, 3, 0x1F, 1])
    struct.pack_into("<HHIHHHH", result, 4, 123, 42, 100000, 32, 32, 10, 100)
    struct.pack_into("<HHIIIH", result, 20, 1, 2, 3, 4, 5, 6)
    return result


def identity():
    return DeviceIdentity(None, None, None, 1, 0)


def test_i2c_info_and_capabilities():
    info = I2cInfo.from_report(identity(), 0, bytes(report()))
    assert info.ten_bit
    assert info.capabilities.write_read and info.capabilities.probe
    assert info.capabilities.count_prefixed_read
    assert info.capabilities.read_direction_probe
    assert (info.clock_hz, info.operation_ms, info.session_id) == (100000, 100, 123)
    assert info.counters == (1, 2, 3, 4, 5, 6)


@pytest.mark.parametrize("offset,value", [
    (0, 0x22), (1, 0x80), (2, 0x20), (3, 0), (38, 1),
])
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
