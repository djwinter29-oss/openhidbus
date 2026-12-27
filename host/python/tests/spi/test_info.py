import struct

import pytest

from openhidbus import DeviceIdentity, SpiInfo


def report():
    data = bytearray(64)
    data[:4] = bytes([0x40, 1, 0x51, 0x1F])
    struct.pack_into("<HH", data, 4, 123, 64)
    struct.pack_into("<III", data, 8, 1_000_000, 100_000, 2_000_000)
    struct.pack_into("<HHHH", data, 20, 8, 8, 16, 10)
    data[28:32] = bytes([2, 0x02, 0x03, 5])
    struct.pack_into("<H", data, 32, 10)
    struct.pack_into("<HIIIHH", data, 34, 1, 2, 3, 4, 5, 6)
    return data


def identity():
    return DeviceIdentity(None, None, None, 0, 1)


def test_spi_info_decodes_capabilities_settings_and_counters():
    info = SpiInfo.from_report(identity(), 0, bytes(report()))

    assert (info.channel, info.state, info.session_id) == (0, 1, 123)
    assert (info.clock_hz, info.operation_ms) == (1_000_000, 10)
    assert info.capabilities.modes == 0x05
    assert info.capabilities.lsb_first
    assert (
        info.capabilities.cs_count,
        info.capabilities.cs_high,
        info.capabilities.max_exchange,
    ) == (2, 2, 16)
    assert info.config_features == 0x1F
    assert (info.settings, info.word_delay_us, info.post_transfer_delay_us) == (
        3, 5, 10
    )
    assert info.counters == (1, 5, 2, 3, 4, 6)


@pytest.mark.parametrize(
    "offset,value",
    [
        (0, 0x42),
        (1, 4),
        (2, 0x53),
        (3, 0x20),
        (30, 0x04),
        (52, 1),
    ],
)
def test_reserved_or_invalid_info_fields_are_rejected(offset, value):
    data = report()
    data[offset] = value
    with pytest.raises(ValueError):
        SpiInfo.from_report(identity(), 0, bytes(data))


@pytest.mark.parametrize(
    "offset,format_,value",
    [
        (4, "<H", 0),
        (6, "<H", 14),
        (8, "<I", 0),
        (12, "<I", 0),
        (26, "<H", 0),
        (28, "<B", 0),
        (29, "<B", 4),
        (24, "<H", 0),
    ],
)
def test_spi_info_limits_and_identity_are_validated(offset, format_, value):
    data = report()
    struct.pack_into(format_, data, offset, value)
    with pytest.raises(ValueError):
        SpiInfo.from_report(identity(), 0, bytes(data))


def test_spi_info_requires_an_advertised_channel():
    with pytest.raises(ValueError):
        SpiInfo.from_report(identity(), 1, bytes(report()))


def test_spi_info_validates_config_feature_dependencies():
    data = report()
    data[3] = 0
    data[30] = 0
    data[31] = 0xFF
    struct.pack_into("<H", data, 32, 0)
    assert SpiInfo.from_report(identity(), 0, bytes(data)).word_delay_us == 0xFF

    data[30] = 0x01
    with pytest.raises(ValueError):
        SpiInfo.from_report(identity(), 0, bytes(data))

    data = report()
    data[3] &= ~0x10
    with pytest.raises(ValueError):
        SpiInfo.from_report(identity(), 0, bytes(data))


def test_spi_info_checks_operation_time_against_worst_case_exchange():
    data = report()
    struct.pack_into("<H", data, 26, 1)
    with pytest.raises(ValueError, match="operation time"):
        SpiInfo.from_report(identity(), 0, bytes(data))
