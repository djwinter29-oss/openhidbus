# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

import struct

import pytest

from openhidbus import I2cCapabilities, TransportError, UnsupportedOperationError
from openhidbus.i2c.commands import I2cTransfer


def request():
    return I2cTransfer(0x1234, 0x50, b"\xaa\xbb", 2, I2cCapabilities(8, 8, 18, True))


def response(seq=0x1234, cmd=0x20, status=0, written=2, read=2, target=0x50, data=b"\x10\x20"):
    return struct.pack("<HBBHHH", seq, cmd, status, written, read, target) + data


def test_request_and_success_response():
    transfer = request()
    assert transfer.encode() == b"\x34\x12\x20\x00\x02\x00\x02\x00\x50\x00\xaa\xbb"
    result = transfer.parse_response(response())
    assert (result.status, result.write_count, result.read_data) == (0, 2, b"\x10\x20")


def test_preserves_partial_failure_and_unknown_write_count():
    result = request().parse_response(response(status=0x13, written=0xFFFF, read=0, data=b""))
    assert (result.status, result.write_count, result.read_data) == (0x13, 0xFFFF, b"")
    result = request().parse_response(response(status=0x12, written=2, read=1, data=b"\x10"))
    assert (result.status, result.write_count, result.read_data) == (0x12, 2, b"\x10")


@pytest.mark.parametrize("message", [
    b"\x00",
    response(seq=1),
    response(cmd=0x21),
    response(target=0x51),
    response(status=0x03, written=0, read=0, data=b""),
    response(written=3),
    response(read=1, data=b"\x10"),
    response(status=0x04, written=1, read=0, data=b""),
    response(status=0x10, written=1, read=0, data=b""),
    response(status=0x11, written=2, read=0, data=b""),
    response(status=0x12, written=1, read=1, data=b"\x10"),
    response(read=2, data=b"\x10"),
])
def test_invalid_response_is_transport_failure(message):
    with pytest.raises(TransportError):
        request().parse_response(message)


def test_request_validation_before_encoding():
    capabilities = I2cCapabilities(2, 2, 14)
    with pytest.raises(ValueError):
        I2cTransfer(0, 0x50, b"\x01", 0, capabilities)
    with pytest.raises(ValueError):
        I2cTransfer(1, 0x50, b"\x01\x02\x03", 0, capabilities)
    with pytest.raises(UnsupportedOperationError):
        I2cTransfer(1, 0x50, b"\x01", 1, capabilities)
    with pytest.raises(UnsupportedOperationError):
        I2cTransfer(1, 0x50, b"", 0, capabilities)


def test_count_prefixed_read_uses_sentinel_and_validates_count():
    capabilities = I2cCapabilities(
        8, 8, 18, write_read=True, count_prefixed_read=True
    )
    transfer = I2cTransfer(
        1, 0x50, b"\x10", 8, capabilities, count_prefixed=True
    )
    assert transfer.encode() == bytes.fromhex(
        "01 00 20 00 01 00 ff ff 50 00 10"
    )

    success = response(
        seq=1, written=1, read=4, data=b"\x03\xaa\xbb\xcc"
    )
    result = transfer.parse_response(success)
    assert (result.status, result.write_count, result.read_data) == (
        0, 1, b"\x03\xaa\xbb\xcc"
    )

    count_error = response(
        seq=1, status=0x16, written=1, read=1, data=b"\x00"
    )
    result = transfer.parse_response(count_error)
    assert (result.status, result.write_count, result.read_data) == (
        0x16, 1, b"\x00"
    )


def test_count_prefixed_read_requires_full_unadvertised_response_capacity():
    capabilities = I2cCapabilities(
        8, 8, 18, write_read=True, count_prefixed_read=True
    )
    with pytest.raises(ValueError, match="response capacity"):
        I2cTransfer(
            1, 0x50, b"\x10", 2, capabilities, count_prefixed=True
        )

    transfer = I2cTransfer(
        1, 0x50, b"\x10", 8, capabilities, count_prefixed=True
    )
    result = transfer.parse_response(
        response(seq=1, written=1, read=4, data=b"\x03\xaa\xbb\xcc")
    )
    assert result.read_data == b"\x03\xaa\xbb\xcc"


@pytest.mark.parametrize(
    "message",
    [
        response(written=1, read=3, data=b"\x03\xaa\xbb"),
        response(written=1, read=1, data=b"\x00"),
        response(status=0x16, written=0, read=1, data=b"\x03"),
        response(status=0x16, written=1, read=0, data=b""),
        response(status=0x13, written=1, read=2, data=b"\x00\xaa"),
    ],
)
def test_invalid_count_prefixed_responses_are_rejected(message):
    capabilities = I2cCapabilities(
        8, 8, 18, write_read=True, count_prefixed_read=True
    )
    transfer = I2cTransfer(
        0x1234, 0x50, b"\xaa\xbb", 8, capabilities, count_prefixed=True
    )
    with pytest.raises(TransportError):
        transfer.parse_response(message)


def test_count_prefixed_read_preserves_reliable_partial_data():
    capabilities = I2cCapabilities(
        8, 8, 18, write_read=True, count_prefixed_read=True
    )
    transfer = I2cTransfer(
        0x1234, 0x50, b"\xaa\xbb", 8, capabilities, count_prefixed=True
    )
    result = transfer.parse_response(
        response(status=0x13, written=2, read=2, data=b"\x03\x10")
    )
    assert result.read_data == b"\x03\x10"


@pytest.mark.parametrize("count", [0, 8, 255])
def test_internal_count_failure_preserves_invalid_count(count):
    capabilities = I2cCapabilities(
        8, 8, 18, write_read=True, count_prefixed_read=True
    )
    transfer = I2cTransfer(
        0x1234, 0x50, b"\xaa\xbb", 8, capabilities, count_prefixed=True
    )
    result = transfer.parse_response(
        response(status=0x15, written=2, read=1, data=bytes([count]))
    )
    assert (result.status, result.write_count, result.read_data) == (
        0x15, 2, bytes([count])
    )


@pytest.mark.parametrize("status,data", [
    (0x15, b"\x00\xaa"),
    (0x15, b"\x08\xaa"),
    (0x13, b"\x00"),
    (0x13, b"\x08"),
])
def test_invalid_count_partial_responses_are_rejected(status, data):
    capabilities = I2cCapabilities(
        8, 8, 18, write_read=True, count_prefixed_read=True
    )
    transfer = I2cTransfer(
        0x1234, 0x50, b"\xaa\xbb", 8, capabilities, count_prefixed=True
    )
    with pytest.raises(TransportError):
        transfer.parse_response(
            response(status=status, written=2, read=len(data), data=data)
        )


def test_read_direction_probe_uses_write_sentinel():
    capabilities = I2cCapabilities(
        8, 8, 18, read_direction_probe=True
    )
    transfer = I2cTransfer(
        7, 0x50, b"", 0, capabilities, read_probe=True
    )
    assert transfer.encode() == bytes.fromhex(
        "07 00 20 00 ff ff 00 00 50 00"
    )
    assert transfer.parse_response(
        response(seq=7, written=0, read=0, data=b"")
    ).status == 0
    assert transfer.parse_response(
        response(seq=7, status=0x10, written=0, read=0, data=b"")
    ).status == 0x10
