# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
# Copyright (c) 2027 Ji Dong

import struct
from dataclasses import replace

import pytest

from openhidbus import DeviceIdentity, SessionMismatchError, SpiInfo
from tests.fixtures import IDENTITY, identity_report, spi_info_report


def report():
    return bytearray(spi_info_report())


def identity():
    return DeviceIdentity.from_report(identity_report())


def test_spi_info_decodes_capabilities_settings_and_counters():
    info = SpiInfo.from_report(identity(), 0, bytes(report()))

    assert (info.channel, info.state, info.session_id) == (0, 1, 42)
    assert (info.clock_hz, info.operation_ms) == (1_000_000, 10)
    assert info.capabilities.modes == 0x05
    assert info.capabilities.lsb_first
    assert (
        info.capabilities.cs_count,
        info.capabilities.cs_high,
        info.capabilities.max_exchange,
    ) == (2, 2, 16)
    assert info.config_features == 0x1F
    assert (info.settings, info.word_delay_us, info.post_transfer_delay_us) == (3, 5, 10)
    assert vars(info.statistics) == dict(
        controls=1, faults=5, transactions=2, tx_bytes=3, rx_bytes=4, discards=6
    )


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


def test_spi_info_rejects_different_identity_session():
    other_session = replace(identity(), session_id=IDENTITY["session_id"] + 1)
    with pytest.raises(SessionMismatchError, match="session"):
        SpiInfo.from_report(other_session, 0, bytes(report()))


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
