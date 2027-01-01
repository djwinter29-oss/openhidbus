# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Opt-in current HIDAPI integration evidence for a selected adapter."""

import os
import sys
from importlib.util import find_spec

import pytest

from openhidbus.adapter import open_adapter
from openhidbus.adapter.runtime.discovery import _load_hid
from openhidbus.adapter.runtime.reports import read_feature_report, read_report_descriptor
from openhidbus.adapter.runtime.reset import (
    ChannelResetAuthorization,
    SystemResetAuthorization,
)
from openhidbus.i2c import open_i2c_channel
from openhidbus.adapter.reports import DeviceIdentity, SystemStatus
from openhidbus.adapter.reports import _validate_reset_ready
from openhidbus.ohbp.descriptor import (
    read_report_declarations,
    validate_report_declarations,
)
from openhidbus.spi import open_spi_channel

_SELECTOR = os.environ.get("OPENHIDBUS_HID_PATH")
_CLOCK_CONFIRMED = os.environ.get("OPENHIDBUS_CONFIRM_CLOCK_CHANGE") == "1"
_CLOCK_CHANNEL = os.environ.get("OPENHIDBUS_I2C_CHANNEL")
_CLOCK_RATE = os.environ.get("OPENHIDBUS_I2C_RATE_HZ")


def _skip_without_binding():
    binding = "hidraw" if sys.platform == "linux" else "hid"
    if find_spec(binding) is None:
        pytest.skip("the hidapi binding is not installed")


def _confirmed(name: str, required: tuple[str, ...]) -> dict[str, str]:
    if os.environ.get(name) != "1":
        pytest.skip(f"set {name}=1 only for the explicitly prepared hardware fixture")
    missing = [key for key in required if not os.environ.get(key)]
    if missing:
        pytest.fail(f"{name}=1 requires: {', '.join(missing)}")
    return {key: os.environ[key] for key in required}


@pytest.mark.skipif(
    _SELECTOR is None,
    reason="set OPENHIDBUS_HID_PATH to an exclusive OHBP HID interface path",
)
def test_hidapi_binding_discovers_exclusive_adapter():
    _skip_without_binding()
    assert _SELECTOR is not None
    device = _load_hid().device()
    try:
        device.open_path(os.fsencode(_SELECTOR))
        reports = read_report_declarations(read_report_descriptor(device))
        identity = DeviceIdentity.from_report(read_feature_report(device, 0x01))
        validate_report_declarations(reports, identity.report_declarations())
        assert identity.i2c_count or identity.spi_count
        reset_report = read_feature_report(device, 0x02)
        assert SystemStatus.from_report(reset_report) is SystemStatus.READY
        _validate_reset_ready(reset_report)
    finally:
        device.close()


@pytest.mark.skipif(
    not (_SELECTOR and _CLOCK_CONFIRMED and _CLOCK_CHANNEL is not None and _CLOCK_RATE is not None),
    reason=(
        "set OPENHIDBUS_HID_PATH, OPENHIDBUS_CONFIRM_CLOCK_CHANGE=1, "
        "OPENHIDBUS_I2C_CHANNEL and OPENHIDBUS_I2C_RATE_HZ"
    ),
)
@pytest.mark.skip(reason="bundled HIDAPI backend does not prove channel Output safety")
def test_hidapi_process_sets_and_verifies_i2c_clock():
    _skip_without_binding()
    assert _SELECTOR is not None
    assert _CLOCK_CHANNEL is not None and _CLOCK_RATE is not None
    channel = int(_CLOCK_CHANNEL)
    rate = int(_CLOCK_RATE)
    with open_adapter(_SELECTOR, bus_io=True) as adapter:
        i2c = open_i2c_channel(adapter, channel)
        try:
            result = i2c.set_clock(rate)
            assert result.accepted_rate_hz == rate
            assert result.info.clock_hz == rate
        finally:
            i2c.close()


@pytest.mark.skipif(_SELECTOR is None, reason="set OPENHIDBUS_HID_PATH")
def test_hidapi_process_reopens_selected_adapter_without_bus_io():
    _skip_without_binding()
    assert _SELECTOR is not None
    identities = []
    for _ in range(2):
        with open_adapter(_SELECTOR) as adapter:
            identities.append(adapter.identity)
    assert identities[0] == identities[1]


@pytest.mark.skipif(_SELECTOR is None, reason="set OPENHIDBUS_HID_PATH")
@pytest.mark.skip(reason="bundled HIDAPI backend does not prove channel Output safety")
def test_hidapi_process_performs_confirmed_i2c_transfer():
    _skip_without_binding()
    assert _SELECTOR is not None
    values = _confirmed(
        "OPENHIDBUS_CONFIRM_I2C_TRANSFER",
        (
            "OPENHIDBUS_I2C_CHANNEL",
            "OPENHIDBUS_I2C_ADDRESS",
            "OPENHIDBUS_I2C_WRITE_HEX",
            "OPENHIDBUS_I2C_READ_LENGTH",
            "OPENHIDBUS_I2C_EXPECTED_HEX",
        ),
    )
    channel = int(values["OPENHIDBUS_I2C_CHANNEL"])
    address = int(values["OPENHIDBUS_I2C_ADDRESS"], 0)
    write = bytes.fromhex(values["OPENHIDBUS_I2C_WRITE_HEX"])
    read_length = int(values["OPENHIDBUS_I2C_READ_LENGTH"], 0)
    expected = bytes.fromhex(values["OPENHIDBUS_I2C_EXPECTED_HEX"])
    assert len(expected) == read_length
    with open_adapter(_SELECTOR, bus_io=True) as adapter:
        i2c = open_i2c_channel(
            adapter,
            channel,
            rate_hz=int(values["OPENHIDBUS_I2C_RATE_HZ"], 0)
            if os.environ.get("OPENHIDBUS_I2C_RATE_HZ")
            else None,
        )
        try:
            assert i2c.transfer(address, write, read_length) == expected
        finally:
            i2c.close()


@pytest.mark.skipif(_SELECTOR is None, reason="set OPENHIDBUS_HID_PATH")
@pytest.mark.skip(reason="bundled HIDAPI backend does not prove channel Output safety")
def test_hidapi_process_performs_confirmed_spi_exchange():
    _skip_without_binding()
    assert _SELECTOR is not None
    values = _confirmed(
        "OPENHIDBUS_CONFIRM_SPI_TRANSFER",
        (
            "OPENHIDBUS_SPI_CHANNEL",
            "OPENHIDBUS_SPI_CS",
            "OPENHIDBUS_SPI_POLARITY_MASK",
            "OPENHIDBUS_SPI_SPEED_HZ",
            "OPENHIDBUS_SPI_WRITE_HEX",
            "OPENHIDBUS_SPI_EXPECTED_HEX",
        ),
    )
    write = bytes.fromhex(values["OPENHIDBUS_SPI_WRITE_HEX"])
    expected = bytes.fromhex(values["OPENHIDBUS_SPI_EXPECTED_HEX"])
    assert len(expected) == len(write)
    chip_select = int(values["OPENHIDBUS_SPI_CS"])
    polarity_mask = int(values["OPENHIDBUS_SPI_POLARITY_MASK"], 0)
    with open_adapter(_SELECTOR, bus_io=True) as adapter:
        spi = open_spi_channel(
            adapter,
            int(values["OPENHIDBUS_SPI_CHANNEL"]),
            polarity_mask,
            no_external_selects=True,
        )
        try:
            result = spi.exchange(
                chip_select,
                0,
                False,
                bool(polarity_mask & (1 << chip_select)),
                int(values["OPENHIDBUS_SPI_SPEED_HZ"], 0),
                write,
                len(write),
            )
            assert result.data == expected
        finally:
            spi.close()


@pytest.mark.skipif(_SELECTOR is None, reason="set OPENHIDBUS_HID_PATH")
@pytest.mark.skip(reason="bundled HIDAPI backend does not prove channel Output safety")
@pytest.mark.parametrize("bus", ["i2c", "spi"])
def test_hidapi_process_performs_confirmed_channel_reset(bus):
    _skip_without_binding()
    assert _SELECTOR is not None
    required = [
        f"OPENHIDBUS_{bus.upper()}_CHANNEL",
        f"OPENHIDBUS_{bus.upper()}_SPEED_HZ" if bus == "spi" else "OPENHIDBUS_I2C_RATE_HZ",
    ]
    if bus == "spi":
        required.append("OPENHIDBUS_SPI_POLARITY_MASK")
    values = _confirmed(f"OPENHIDBUS_CONFIRM_{bus.upper()}_RESET", tuple(required))
    channel_number = int(values[f"OPENHIDBUS_{bus.upper()}_CHANNEL"])
    with open_adapter(_SELECTOR) as adapter:
        if bus == "i2c":
            channel = open_i2c_channel(
                adapter, channel_number, rate_hz=int(values["OPENHIDBUS_I2C_RATE_HZ"], 0)
            )
            channel.set_clock(int(values["OPENHIDBUS_I2C_RATE_HZ"], 0))
            expected_clock_was_set = True
        else:
            channel = open_spi_channel(
                adapter,
                channel_number,
                int(values["OPENHIDBUS_SPI_POLARITY_MASK"], 0),
                no_external_selects=True,
            )
            channel.set_clock(int(values["OPENHIDBUS_SPI_SPEED_HZ"], 0))
            expected_clock_was_set = True
        try:
            result = channel.reset(
                ChannelResetAuthorization(
                    synchronized_history=True,
                    board_reset_safe=True,
                    clock_was_set=expected_clock_was_set,
                )
            )
            assert result.status == 0
        finally:
            channel.close()


@pytest.mark.skipif(_SELECTOR is None, reason="set OPENHIDBUS_HID_PATH")
def test_hidapi_process_confirms_system_reset_and_reconnect():
    _skip_without_binding()
    assert _SELECTOR is not None
    values = _confirmed(
        "OPENHIDBUS_CONFIRM_SYSTEM_RESET",
        ("OPENHIDBUS_RESET_TIMEOUT",),
    )
    with open_adapter(_SELECTOR) as adapter:
        prior_identity = adapter.identity
        outcome = adapter.request_system_reset(SystemResetAuthorization(True, True))
        returned = adapter.wait_for_system_reset(
            outcome,
            timeout=float(values["OPENHIDBUS_RESET_TIMEOUT"]),
        )
        with returned:
            assert returned.identity.session_id != prior_identity.session_id
            assert returned.identity.i2c_count == prior_identity.i2c_count
            assert returned.identity.spi_count == prior_identity.spi_count
