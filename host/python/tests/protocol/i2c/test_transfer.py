import struct

import pytest

from openhidbus import I2cCapabilities, TransportError, UnsupportedOperationError
from openhidbus.protocol.i2c.transfer import I2cTransfer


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
