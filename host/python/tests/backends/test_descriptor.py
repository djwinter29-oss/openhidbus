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
