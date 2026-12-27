import pytest

from openhidbus import TransportError
from openhidbus.protocol.hid import (
    ResponseReassembler,
    fragment_message,
    normalize_report,
)


@pytest.mark.parametrize("size", [10, 60, 61, 120, 1022])
def test_framing_and_reassembly(size):
    message = bytes(index % 256 for index in range(size))
    frames = fragment_message(0x21, message, 1022)
    assert all(len(frame) == 64 for frame in frames)
    assert frames[0][1] & 1 and frames[-1][1] & 2
    assert all(not any(frame[4 + frame[3]:]) for frame in frames)
    assembler = ResponseReassembler(0x21, 1022)
    for frame in frames[:-1]:
        assert assembler.feed(frame) is None
    assert assembler.feed(frames[-1]) == message
    with pytest.raises(TransportError):
        assembler.feed(frames[-1])


def test_known_wire_frame():
    message = b"\x01\x00\x20\x00\x01\x00\x00\x00\x50\x00\xab"
    assert fragment_message(0x21, message, 64) == (
        b"\x21\x03\x00\x0b" + message + bytes(49),
    )


@pytest.mark.parametrize("mutation", ["size", "id", "flags", "index", "length", "short"])
def test_invalid_frame_fails_permanently(mutation):
    frame = bytearray(fragment_message(0x21, bytes(11), 64)[0])
    if mutation == "size":
        frame.pop()
    elif mutation == "id":
        frame[0] = 0x23
    elif mutation == "flags":
        frame[1] = 0x83
    elif mutation == "index":
        frame[2] = 1
    elif mutation == "length":
        frame[3] = 0
    else:
        frame[3] = 9
    assembler = ResponseReassembler(0x21, 64)
    with pytest.raises(TransportError):
        assembler.feed(bytes(frame))
    with pytest.raises(TransportError):
        assembler.feed(fragment_message(0x21, bytes(11), 64)[0])


def test_unexpected_start_and_size_limit_are_rejected():
    frames = fragment_message(0x21, bytes(120), 120)
    assembler = ResponseReassembler(0x21, 120)
    assembler.feed(frames[0])
    with pytest.raises(TransportError):
        assembler.feed(frames[0])
    with pytest.raises(TransportError):
        ResponseReassembler(0x21, 60).feed(frames[0])


def test_normalization_does_not_double_prefix():
    canonical = bytes([0x21]) + bytes(63)
    assert normalize_report(canonical, 0x21) == canonical
    assert normalize_report(canonical[1:], 0x21) == canonical
    with pytest.raises(TransportError):
        normalize_report(canonical, 0x23)
    with pytest.raises(TransportError):
        normalize_report(bytes(62), 0x21)


def test_legacy_framing_module_reexports_hid_helpers():
    from openhidbus.protocol.framing import (
        ResponseReassembler as LegacyReassembler,
    )
    from openhidbus.protocol.framing import (
        fragment_message as legacy_fragment_message,
    )
    from openhidbus.protocol.framing import (
        normalize_report as legacy_normalize_report,
    )

    assert LegacyReassembler is ResponseReassembler
    assert legacy_fragment_message is fragment_message
    assert legacy_normalize_report is normalize_report
