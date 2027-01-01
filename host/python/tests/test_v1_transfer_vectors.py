# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Consume independently authored OHBP v1 I²C and SPI transfer vectors."""

import json
from pathlib import Path

import pytest

from openhidbus import TransportError, UnsupportedOperationError
from openhidbus.ohbp.i2c_commands import I2cTransfer
from openhidbus.ohbp.i2c_info import I2cCapabilities
from openhidbus.ohbp.spi_commands import SpiExchange
from openhidbus.ohbp.spi_info import SpiCapabilities

_VECTORS = json.loads(
    Path(__file__)
    .with_name("vectors")
    .joinpath("ohbp-v1-transfer.json")
    .read_text(encoding="utf-8")
)


def _i2c_transfer(vector):
    return I2cTransfer(
        vector["seq"],
        vector["address"],
        bytes.fromhex(vector["write"]),
        vector["read_length"],
        I2cCapabilities(**vector["capabilities"]),
        count_prefixed=vector.get("count_prefixed", False),
        read_probe=vector.get("read_probe", False),
    )


def _spi_exchange(vector):
    return SpiExchange(
        seq=vector["seq"],
        chip_select=vector["chip_select"],
        mode=vector["mode"],
        lsb_first=vector["lsb_first"],
        cs_high=vector["cs_high"],
        half_duplex=vector["half_duplex"],
        write=bytes.fromhex(vector["write"]),
        read_length=vector["read_length"],
        capabilities=SpiCapabilities(**vector["capabilities"]),
        fill=vector["fill"],
    )


@pytest.mark.parametrize("vector", _VECTORS["i2c"], ids=lambda vector: vector["name"])
def test_i2c_v1_golden_vectors(vector):
    transfer = _i2c_transfer(vector)
    assert transfer.encode() == bytes.fromhex(vector["request"])
    result = transfer.parse_response(bytes.fromhex(vector["response"]))
    assert result.status == vector["status"]
    assert result.write_count == vector["write_count"]
    assert result.read_data.hex() == vector["read_data"]


@pytest.mark.parametrize("vector", _VECTORS["spi"], ids=lambda vector: vector["name"])
def test_spi_v1_golden_vectors(vector):
    exchange = _spi_exchange(vector)
    assert exchange.encode() == bytes.fromhex(vector["request"])
    result = exchange.parse_response(bytes.fromhex(vector["response"]))
    assert result.status == vector["status"]
    assert result.write_count == vector["write_count"]
    assert result.read_data.hex() == vector["read_data"]


@pytest.mark.parametrize(
    "vector",
    _VECTORS["invalid_responses"],
    ids=lambda vector: f"{vector['bus']}-{vector['name']}",
)
def test_v1_invalid_responses_are_rejected(vector):
    family = _VECTORS[vector["bus"]]
    request_vector = next(item for item in family if item["name"] == vector["based_on"])
    codec = (
        _i2c_transfer(request_vector) if vector["bus"] == "i2c" else _spi_exchange(request_vector)
    )

    with pytest.raises(TransportError):
        codec.parse_response(bytes.fromhex(vector["response"]))


def test_spi_exchange_rejects_mismatched_correlation_and_invalid_progress():
    vector = next(item for item in _VECTORS["spi"] if item["name"] == "full-duplex")
    exchange = _spi_exchange(vector)
    response = bytearray.fromhex(vector["response"])

    response[8] ^= 0x01
    with pytest.raises(TransportError):
        exchange.parse_response(bytes(response))

    response = bytearray.fromhex(vector["response"])
    response[4:6] = b"\x00\x00"
    with pytest.raises(TransportError):
        exchange.parse_response(bytes(response))


def test_spi_exchange_rejects_unrepresentable_requests_before_encoding():
    vector = next(item for item in _VECTORS["spi"] if item["name"] == "full-duplex")
    vector = dict(vector)
    with pytest.raises(UnsupportedOperationError):
        _spi_exchange(
            {**vector, "mode": 0, "capabilities": {**vector["capabilities"], "modes": 0b1000}}
        )
    with pytest.raises(ValueError):
        _spi_exchange({**vector, "read_length": 9})
    with pytest.raises(ValueError):
        _spi_exchange({**vector, "write": "", "read_length": 0})


def test_spi_half_duplex_does_not_accept_read_progress_before_write_finishes():
    vector = next(item for item in _VECTORS["spi"] if item["name"] == "half-duplex")
    exchange = _spi_exchange(vector)
    response = bytearray.fromhex(vector["response"])
    response[4:6] = b"\x01\x00"
    with pytest.raises(TransportError):
        exchange.parse_response(bytes(response))


def test_spi_exchange_rejects_unknown_command_for_assigned_command_id():
    vector = next(item for item in _VECTORS["spi"] if item["name"] == "full-duplex")
    exchange = _spi_exchange(vector)
    response = bytearray.fromhex(vector["response"])
    response[3] = 0x03
    response[4:8] = b"\x00\x00\x00\x00"
    del response[10:]
    with pytest.raises(TransportError):
        exchange.parse_response(bytes(response))
