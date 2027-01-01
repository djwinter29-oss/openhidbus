# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Fake HID adapter shared by CLI tests."""

from types import SimpleNamespace

from openhidbus.errors import UnsupportedOperationError, _cleanup_preserving_error
from openhidbus.ohbp import AdapterHandle
from openhidbus.ohbp.i2c_commands import I2cTransferResult
from openhidbus.ohbp.reports import DeviceIdentity


class FakeAdapter(AdapterHandle):
    def __init__(self, *, i2c=None, spi=None):
        self._i2c = i2c
        self._spi = spi
        self.closed = 0
        self.selector = "adapter"
        super().__init__(DeviceIdentity(None, None, None, 1, 1, 42))

    def __enter__(self):
        return self

    def get_device_info(self):
        return self.identity

    def __exit__(self, exc_type, exc_value, traceback):
        _cleanup_preserving_error(self.close, exc_value)

    def _i2c_channel(self, channel):
        assert channel == 0
        if self._i2c is None:
            raise ValueError("I2C channel is not available")
        return self._i2c

    def _spi_channel(self, channel):
        assert channel == 0
        if self._spi is None:
            raise ValueError("SPI channel is not available")
        return self._spi

    def get_i2c_info(self, channel, *, diagnostic=False):
        return SimpleNamespace(
            capabilities=self._i2c_channel(channel).capabilities, clock_hz=400_000
        )

    def i2c_transfer(self, channel, address, write, read_length, *, rate_hz=None):
        data = self._i2c_channel(channel).transfer(address, write, read_length, rate_hz=rate_hz)
        return I2cTransferResult(0, len(write), data)

    def spi_setup(
        self,
        channel,
        expected_cs_high,
        *,
        no_external_selects=False,
        external_select_coordinator=None,
    ):
        assert no_external_selects
        self._spi_channel(channel).board_polarity_mask = expected_cs_high

    def get_spi_info(self, channel):
        assert channel == 0
        if self._spi is None:
            raise ValueError("SPI channel has no valid INFO snapshot")
        return SimpleNamespace(capabilities=self._spi.capabilities)

    def close(self):
        self.closed += 1
        for channel in (self._i2c, self._spi):
            if channel is not None:
                channel.close()

    def _read_feature(self, report_id, *, diagnostic=False):
        raise UnsupportedOperationError("fake has no raw Feature reports")

    def _write_feature(self, report_id, payload):
        raise UnsupportedOperationError("fake has no raw Feature writes")

    def _channel(self, report_id, max_message_size, operation_ms):
        raise UnsupportedOperationError("fake has no raw channel I/O")

    def _existing_channel(self, report_id):
        return None

    def _fail_identity(self, error):
        raise error
