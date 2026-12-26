import struct

import pytest

from openhidbus.protocol.i2c.info import I2cInfo
from openhidbus.protocol.identity import DeviceIdentity


def report():
    result = bytearray(64)
    result[:4] = bytes([0x20, 7, 3, 1])
    struct.pack_into("<HHHIHH", result, 4, 32, 32, 42, 100000, 10, 100)
    struct.pack_into("<7I", result, 18, *range(7))
    struct.pack_into("<I", result, 46, 123)
    return result


def identity():
    return DeviceIdentity(None, None, None, 1, 0)


def test_i2c_info_and_capabilities():
    info = I2cInfo.from_report(identity(), 0, bytes(report()))
    assert info.ten_bit and info.capabilities.write_read and info.capabilities.probe
    assert (info.clock_hz, info.operation_ms, info.session_id) == (100000, 100, 123)
    assert info.counters == tuple(range(7))


@pytest.mark.parametrize("offset,value", [
    (0, 0x22), (1, 0x80), (2, 4), (3, 0), (50, 1),
])
def test_invalid_info_fields_are_rejected(offset, value):
    data = report()
    data[offset] = value
    with pytest.raises(ValueError):
        I2cInfo.from_report(identity(), 0, bytes(data))


def test_limits_session_timing_and_identity_counts_checked():
    for offset, fmt, value in [(4, "<H", 0), (8, "<H", 13), (10, "<I", 0), (16, "<H", 1), (46, "<I", 0)]:
        data = report()
        struct.pack_into(fmt, data, offset, value)
        with pytest.raises(ValueError):
            I2cInfo.from_report(identity(), 0, bytes(data))
    with pytest.raises(ValueError):
        I2cInfo.from_report(identity(), 1, bytes(report()))


def test_combined_timing_checked_at_exact_boundary():
    data = report()
    # 7-bit combined max transfer: 9*(32+32+2)+3 = 597 bit times.
    data[1] = 2
    struct.pack_into("<IHH", data, 10, 597000, 0, 1)
    assert I2cInfo.from_report(identity(), 0, bytes(data)).operation_ms == 1
    struct.pack_into("<I", data, 10, 596999)
    with pytest.raises(ValueError):
        I2cInfo.from_report(identity(), 0, bytes(data))
