# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Opt-in current HIDAPI integration evidence for a selected adapter."""

import os

import pytest

from openhidbus.adapter import open_adapter
from openhidbus.backends.descriptor import (
    read_report_declarations,
    validate_report_declarations,
)
from openhidbus.backends.hidapi import read_feature_report, read_report_descriptor
from openhidbus.backends.hidapi_process import ProcessHidDevice
from openhidbus.codecs import DeviceIdentity, SystemStatus, _validate_reset_ready
from openhidbus.i2c import open_i2c_channel

_SELECTOR = os.environ.get("OPENHIDBUS_HID_PATH")
_CLOCK_CONFIRMED = os.environ.get("OPENHIDBUS_CONFIRM_CLOCK_CHANGE") == "1"
_CLOCK_CHANNEL = os.environ.get("OPENHIDBUS_I2C_CHANNEL")
_CLOCK_RATE = os.environ.get("OPENHIDBUS_I2C_RATE_HZ")


@pytest.mark.skipif(
    _SELECTOR is None,
    reason="set OPENHIDBUS_HID_PATH to an exclusive OHBP HID interface path",
)
def test_hidapi_016_process_discovers_exclusive_adapter():
    hid = pytest.importorskip("hid")
    version = getattr(hid, "__version__", None)
    if version is None or not version.startswith(("0.15.", "0.16.")):
        pytest.skip("this opt-in test requires HIDAPI 0.15 or 0.16")
    assert _SELECTOR is not None
    device = ProcessHidDevice()
    try:
        device.open_path(os.fsencode(_SELECTOR))
        reports = read_report_declarations(read_report_descriptor(device))
        identity = DeviceIdentity.from_report(read_feature_report(device, 0x01))
        validate_report_declarations(reports, identity)
        assert identity.i2c_count or identity.spi_count
        reset_report = read_feature_report(device, 0x02)
        assert SystemStatus.from_report(reset_report) is SystemStatus.READY
        _validate_reset_ready(reset_report)
    finally:
        device.close()


@pytest.mark.skipif(
    not (
        _SELECTOR
        and _CLOCK_CONFIRMED
        and _CLOCK_CHANNEL is not None
        and _CLOCK_RATE is not None
    ),
    reason=(
        "set OPENHIDBUS_HID_PATH, OPENHIDBUS_CONFIRM_CLOCK_CHANGE=1, "
        "OPENHIDBUS_I2C_CHANNEL and OPENHIDBUS_I2C_RATE_HZ"
    ),
)
def test_hidapi_016_process_sets_and_verifies_i2c_clock():
    hid = pytest.importorskip("hid")
    version = getattr(hid, "__version__", None)
    if version is None or not version.startswith(("0.15.", "0.16.")):
        pytest.skip("this opt-in test requires HIDAPI 0.15 or 0.16")
    assert _SELECTOR is not None
    assert _CLOCK_CHANNEL is not None and _CLOCK_RATE is not None
    channel = int(_CLOCK_CHANNEL)
    rate = int(_CLOCK_RATE)
    with open_adapter(_SELECTOR, unverified_bus_io=True) as adapter:
        i2c = open_i2c_channel(adapter, channel)
        try:
            result = i2c.set_clock(rate)
            assert result.accepted_rate_hz == rate
            assert result.info.clock_hz == rate
        finally:
            i2c.close()
