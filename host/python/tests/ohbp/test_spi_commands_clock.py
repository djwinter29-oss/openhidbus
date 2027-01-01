# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
# Copyright (c) 2027 Ji Dong

import pytest

from openhidbus import TransportError
from openhidbus.ohbp.spi_commands import SpiClock


def test_spi_clock_checks_ceiling_and_known_current_rate():
    clock = SpiClock(7, 6_000_000, 1_000_000, 8_000_000, 4_000_000)
    assert clock.encode().hex() == "07004100000000000000808d5b00"
    assert clock.parse_response(bytes.fromhex("0700410000000000000000093d00")) == (0, 4_000_000)
    assert clock.parse_response(bytes.fromhex("07004109000000000000")) == (9, None)
    with pytest.raises(TransportError):
        clock.parse_response(bytes.fromhex("0700410000000000000080841e00"))


def test_spi_clock_allows_lower_rate_if_current_exceeds_ceiling():
    clock = SpiClock(7, 3_000_000, 1_000_000, 8_000_000, 4_000_000)
    assert clock.parse_response(bytes.fromhex("0700410000000000000080841e00")) == (0, 2_000_000)


def test_spi_clock_requires_maximum_when_ceiling_covers_it():
    clock = SpiClock(7, 8_000_000, 1_000_000, 8_000_000, 4_000_000)
    with pytest.raises(TransportError):
        clock.parse_response(bytes.fromhex("0700410000000000000000093d00"))


@pytest.mark.parametrize(
    "values",
    [
        (999_999, 1_000_000, 8_000_000, 4_000_000),
        (6_000_000, 1_000_000, 8_000_000, 9_000_000),
        (2**32, 1_000_000, 8_000_000, 4_000_000),
        (True, 1_000_000, 8_000_000, 4_000_000),
    ],
)
def test_spi_clock_rejects_invalid_limits(values):
    with pytest.raises(ValueError):
        SpiClock(7, *values)


@pytest.mark.parametrize(
    "response",
    [
        "07004104000000000000",  # UNSUPPORTED does not apply to SPI clock
        "0700410900000000000000",  # error response has payload
        "0700410000000000010000093d00",  # mismatched target
    ],
)
def test_spi_clock_rejects_invalid_response_shapes(response):
    clock = SpiClock(7, 6_000_000, 1_000_000, 8_000_000, 4_000_000)
    with pytest.raises(TransportError):
        clock.parse_response(bytes.fromhex(response))
