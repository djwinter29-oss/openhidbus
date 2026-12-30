# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""HID report declarations are checked before channel Output."""

import pytest

from openhidbus.backends.descriptor import (
    read_report_declarations,
    validate_report_declarations,
)
from openhidbus.codecs import DeviceIdentity
from openhidbus.errors import TransportError
from tests.backends.fakes import FakeHidDevice
from tests.fixtures import identity_report


def test_descriptor_declarations_match_validated_identity():
    descriptor = bytes(FakeHidDevice().get_report_descriptor())
    declarations = read_report_declarations(descriptor)
    validate_report_declarations(declarations, DeviceIdentity.from_report(identity_report()))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("wrong-usage", "Feature report 0x40 has usage 0x05; expected 0x06"),
        ("missing", "missing Feature report 0x40"),
        ("unexpected", "unexpected Feature report 0x42"),
    ],
)
def test_descriptor_mismatch_identifies_report(change, message):
    declarations = read_report_declarations(bytes(FakeHidDevice().get_report_descriptor()))
    if change == "wrong-usage":
        declarations[(11, 0x40)] = 0x05
    elif change == "missing":
        del declarations[(11, 0x40)]
    else:
        declarations[(11, 0x42)] = 0x06
    with pytest.raises(TransportError, match=message):
        validate_report_declarations(declarations, DeviceIdentity.from_report(identity_report()))


@pytest.mark.parametrize(
    ("original", "replacement"),
    [
        ("85 01 09 04 95 3f b1 02", "85 01 09 05 95 3f b1 02"),
        ("85 01 09 04 95 3f b1 02", "85 01 09 04 95 3e b1 02"),
        ("85 01 09 04 95 3f b1 02", "85 01 09 04 95 3f b1 03"),
        ("85 40 09 06 95 3f b1 02", "85 42 09 06 95 3f b1 02"),
        ("85 40 09 06 95 3f b1 02", ""),
        (
            "85 40 09 06 95 3f b1 02",
            "85 40 09 06 95 3f b1 02 85 40 09 06 95 3f b1 02",
        ),
    ],
)
def test_malformed_or_mismatched_declarations_are_rejected(original, replacement):
    descriptor = bytes(FakeHidDevice().get_report_descriptor())
    altered = descriptor.replace(bytes.fromhex(original), bytes.fromhex(replacement))
    assert altered != descriptor
    with pytest.raises(TransportError):
        declarations = read_report_declarations(altered)
        validate_report_declarations(declarations, DeviceIdentity.from_report(identity_report()))


_BASE = bytes(FakeHidDevice().get_report_descriptor())
_FIRST_FEATURE = bytes.fromhex("85 01 09 04 95 3f b1 02")


@pytest.mark.parametrize(
    ("descriptor", "message"),
    [
        (b"", "empty or potentially truncated"),
        (_BASE + bytes(4096 - len(_BASE)), "empty or potentially truncated"),
        (bytes.fromhex("fe") + _BASE, "long item"),
        (_BASE + bytes.fromhex("26 ff"), "truncated HID descriptor item"),
        (bytes.fromhex("a4") * 9 + _BASE, "global stack exceeds limit"),
        (bytes.fromhex("b4") + _BASE, "invalid HID global pop"),
        (_BASE + bytes.fromhex("a4"), "incomplete HID report descriptor"),
        (
            _BASE.replace(_FIRST_FEATURE, bytes.fromhex("85 01 19 04 95 3f b1 02")),
            "unsupported HID local item",
        ),
        (
            _BASE.replace(_FIRST_FEATURE, bytes.fromhex("85 01 09 04 09 04 95 3f b1 02")),
            "unsupported HID local item",
        ),
        (bytes.fromhex("d0") + _BASE, "unsupported HID main item"),
        (bytes.fromhex("0c") + _BASE, "unsupported HID descriptor item"),
        (bytes.fromhex("c0") + _BASE, "invalid HID collection end"),
        (_BASE[:-1] + bytes.fromhex("0a 42 48 a1 01 c0"), "invalid HID application collection"),
        (_BASE + _FIRST_FEATURE, "invalid HID report declaration"),
    ],
)
def test_structurally_invalid_descriptors_are_rejected(descriptor, message):
    with pytest.raises(TransportError, match=message):
        read_report_declarations(descriptor)


def test_descriptor_restores_globals_and_accepts_extended_usage():
    pushed = _BASE.replace(
        _FIRST_FEATURE,
        bytes.fromhex("a4 85 07 75 10 b4 85 01 0b 04 00 4f ff 95 3f b1 02"),
    )

    assert read_report_declarations(pushed) == read_report_declarations(_BASE)
