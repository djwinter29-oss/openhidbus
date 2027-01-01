# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""OHBP-owned Feature report interpretation."""

import pytest

from openhidbus.errors import TransportError
from openhidbus.ohbp._adapter import DeviceIdentity, SystemStatus
from tests.fixtures import IDENTITY, identity_report


def identity():
    return bytearray(identity_report())


def test_identity_and_derived_report_ids():
    result = DeviceIdentity.from_report(bytes(identity()))
    assert result.mcu_name == IDENTITY["mcu_name"]
    assert result.board_name == IDENTITY["board_name"]
    assert result.firmware_version is not None
    assert list(result.firmware_version) == IDENTITY["firmware_version"]
    assert result.session_id == IDENTITY["session_id"]
    assert result.i2c_count == IDENTITY["i2c_count"]
    assert result.spi_count == IDENTITY["spi_count"]
    assert result.i2c_report_ids() == ((0x20, 0x21), (0x22, 0x23))
    assert result.spi_report_ids() == ((0x40, 0x41),)


def test_invalid_names_and_unknown_firmware_are_not_used():
    report = identity()
    report[16:24] = b"A\x00B\x00\x00\x00\x00\x00"
    report[8:16] = b"\xff" * 8
    report[24:27] = b"\x00" * 3
    result = DeviceIdentity.from_report(bytes(report))
    assert result.mcu_name is None and result.board_name is None
    assert result.firmware_version is None


@pytest.mark.parametrize(
    "offset,value",
    [(0, 2), (1, 0), (5, 2), (27, 17), (28, 17), (63, 1)],
)
def test_invalid_identity_is_rejected(offset, value):
    report = identity()
    report[offset] = value
    with pytest.raises(ValueError):
        DeviceIdentity.from_report(bytes(report))


def test_empty_channels_and_truncated_identity_are_rejected():
    report = identity()
    report[27:29] = b"\x00\x00"
    with pytest.raises(ValueError):
        DeviceIdentity.from_report(bytes(report))
    with pytest.raises(ValueError):
        DeviceIdentity.from_report(bytes(identity()[:-1]))


def test_zero_session_id_is_rejected():
    report = identity()
    report[6:8] = b"\x00\x00"
    with pytest.raises(ValueError, match="session"):
        DeviceIdentity.from_report(bytes(report))


@pytest.mark.parametrize("status", [0, 1])
def test_adapter_reset_status_is_decoded(status):
    report = bytes((0x02, status)) + bytes(62)
    assert SystemStatus.from_report(report) == status


def test_adapter_reset_status_rejects_reserved_fields():
    with pytest.raises(TransportError, match="System Reset"):
        SystemStatus.from_report(bytes((0x02, 0, 1)) + bytes(61))
