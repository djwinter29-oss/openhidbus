# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

import pytest

from openhidbus import TransportError
from openhidbus.ohbp._stream import StreamHeader


def test_stream_header_round_trip_leaves_command_payload_to_codec():
    header = StreamHeader(
        seq=7,
        cmd=0x20,
        status=0,
        write_count=1,
        read_count=2,
        target=0x50,
    )
    message = header.encode() + b"\x10\x20"
    assert header.encode() == bytes.fromhex("07 00 20 00 01 00 02 00 50 00")
    assert StreamHeader.decode(message) == header


@pytest.mark.parametrize(
    "values",
    [
        (0, 0x20, 0, 0, 0, 0),
        (1, 0x100, 0, 0, 0, 0),
        (1, 0x20, 0, 0x10000, 0, 0),
        (1, 0x20, 0, 0, 0, -1),
        (True, 0x20, 0, 0, 0, 0),
    ],
)
def test_stream_header_rejects_unrepresentable_values(values):
    with pytest.raises(ValueError):
        StreamHeader(*values)


def test_stream_header_decode_rejects_short_or_zero_sequence():
    with pytest.raises(TransportError):
        StreamHeader.decode(bytes(9))
    with pytest.raises(TransportError):
        StreamHeader.decode(bytes(10))
