# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
# Copyright (c) 2027 Ji Dong

import pytest

from openhidbus import TransportError
from openhidbus.ohbp.i2c_commands import I2cClock


def test_i2c_clock_request_and_response_wire_bytes():
    clock = I2cClock(0x1234, 100_000)
    assert clock.encode().hex() == "34122100000000000000a0860100"
    assert clock.parse_response(bytes.fromhex("34122100000000000000a0860100")) == (0, 100_000)
    assert clock.parse_response(bytes.fromhex("34122104000000000000")) == (4, None)
    assert clock.parse_response(bytes.fromhex("34122115000000000000")) == (0x15, None)


@pytest.mark.parametrize("rate", [0, 1_000_001, True])
def test_i2c_clock_rejects_invalid_rate(rate):
    with pytest.raises(ValueError):
        I2cClock(1, rate)


@pytest.mark.parametrize("seq", [0, 65536, True])
def test_i2c_clock_rejects_invalid_sequence(seq):
    with pytest.raises(ValueError):
        I2cClock(seq, 100_000)


@pytest.mark.parametrize(
    "response",
    [
        "34122100000000000000a1860100",  # non-exact I2C rate
        "34122100000000000000",  # short successful result
        "35122100000000000000a0860100",  # wrong sequence
        "34122103000000000000",  # inapplicable status
        "34122104010000000000",  # nonzero count
    ],
)
def test_i2c_clock_rejects_invalid_responses(response):
    with pytest.raises(TransportError):
        I2cClock(0x1234, 100_000).parse_response(bytes.fromhex(response))
