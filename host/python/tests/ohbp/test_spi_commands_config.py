# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
# Copyright (c) 2027 Ji Dong

import pytest

from openhidbus import (
    DeviceIdentity,
    SpiInfo,
    TransportError,
    UnsupportedOperationError,
)
from openhidbus.ohbp.spi_commands import SpiConfiguration
from tests.fixtures import identity_report, spi_info_report


def _info():
    return SpiInfo.from_report(DeviceIdentity.from_report(identity_report()), 0, spi_info_report())


def test_spi_configuration_wire_request_and_echo():
    config = SpiConfiguration(1, _info(), 2, 0, 0, 0)
    assert config.encode().hex() == "010043000000000000000200000000"
    assert config.parse_response(bytes.fromhex("010043000000000000000200000000")) == 0
    assert config.parse_response(bytes.fromhex("01004306000000000000")) == 6
    assert config.parse_response(bytes.fromhex("01004315000000000000")) == 0x15


@pytest.mark.parametrize(
    "response",
    [
        "010043000000000000000000000000",  # incorrect successful echo
        "0100430000000000000002000000",  # short successful payload
        "010043080000000000000200000000",  # error with payload
        "0100430b000000000000",  # status cannot apply
        "010043000000000100000200000000",  # nonzero count
    ],
)
def test_spi_configuration_rejects_bad_response(response):
    with pytest.raises(TransportError):
        SpiConfiguration(1, _info(), 2, 0, 0, 0).parse_response(bytes.fromhex(response))


@pytest.mark.parametrize(
    "values",
    [
        (4, 0, 0, 0),
        (2, 4, 0, 0),
        (2, 0, 65536, 0),
        (2, 0, 0, 255),
        (True, 0, 0, 0),
    ],
)
def test_spi_configuration_rejects_invalid_fields(values):
    with pytest.raises(ValueError):
        SpiConfiguration(1, _info(), *values)


def test_spi_configuration_rejects_delays_outside_operation_budget():
    with pytest.raises(ValueError, match="timing"):
        SpiConfiguration(1, _info(), 2, 0, 65535, 254)


def test_spi_configuration_rejects_unsupported_settings():
    report = bytearray(spi_info_report())
    report[3] = 0
    report[30] = 0
    report[31] = 0xFF
    report[32:34] = b"\x00\x00"
    info = SpiInfo.from_report(DeviceIdentity.from_report(identity_report()), 0, bytes(report))
    for fields in [(0, 0, 0, 0), (2, 1, 0, 0), (2, 2, 0, 0), (2, 0, 1, 0), (2, 0, 0, 1)]:
        with pytest.raises(UnsupportedOperationError):
            SpiConfiguration(1, info, *fields)
    assert SpiConfiguration(1, info, 2, 0, 0, 0).encode().endswith(b"\x02\x00\x00\x00\x00")
