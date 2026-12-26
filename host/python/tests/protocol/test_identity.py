import pytest

from openhidbus.protocol.identity import DeviceIdentity


def identity():
    report = bytearray(64)
    report[0:5] = b"\x01OHB1"
    report[5:13] = b"MCU\x00\x00\x00\x00\x00"
    report[13:21] = b"BOARD123"
    report[21:27] = bytes([1, 1, 2, 3, 2, 1])
    return report


def test_identity_and_derived_report_ids():
    result = DeviceIdentity.from_report(bytes(identity()))
    assert result.mcu_name == "MCU"
    assert result.board_name == "BOARD123"
    assert result.firmware_version == (1, 2, 3)
    assert result.i2c_report_ids() == ((0x20, 0x21), (0x22, 0x23))
    assert result.spi_report_ids() == ((0x40, 0x41),)


def test_invalid_names_and_unknown_firmware_are_not_used():
    report = identity()
    report[5:13] = b"A\x00B\x00\x00\x00\x00\x00"
    report[13:21] = b"\xff" * 8
    report[22:25] = b"\x00" * 3
    result = DeviceIdentity.from_report(bytes(report))
    assert result.mcu_name is None and result.board_name is None
    assert result.firmware_version is None


@pytest.mark.parametrize(
    "offset,value",
    [(0, 2), (1, 0), (21, 2), (25, 17), (26, 17), (63, 1)],
)
def test_invalid_identity_is_rejected(offset, value):
    report = identity()
    report[offset] = value
    with pytest.raises(ValueError):
        DeviceIdentity.from_report(bytes(report))


def test_empty_channels_and_truncated_identity_are_rejected():
    report = identity()
    report[25:27] = b"\x00\x00"
    with pytest.raises(ValueError):
        DeviceIdentity.from_report(bytes(report))
    with pytest.raises(ValueError):
        DeviceIdentity.from_report(bytes(identity()[:-1]))
