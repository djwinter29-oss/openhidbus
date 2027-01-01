# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Fake HID adapter shared by CLI tests."""

from types import SimpleNamespace

from openhidbus.errors import DeviceError, UnsupportedOperationError, _cleanup_preserving_error
from openhidbus.ohbp import Adapter
from openhidbus.ohbp._adapter import DeviceIdentity
from openhidbus.ohbp._stream import I2cTransferResult


class FakeAdapter(Adapter):
    selector = "adapter"

    def __init__(self, *, i2c=None, spi=None):
        self._i2c = i2c
        self._spi = spi
        self.close_calls = 0
        self.i2c_set_clock_rates = []
        self.spi_set_clock_rates = []
        self.spi_set_config_values = []
        self.selector = "adapter"
        super().__init__(
            SimpleNamespace(
                identity=DeviceIdentity(None, None, None, 1, 1, 42),
                complete_discovery=lambda **kwargs: None,
            )
        )

    def __enter__(self):
        return self

    def get_device_info(self):
        return self.identity

    @property
    def closed(self) -> bool:
        return bool(self.close_calls)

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
            capabilities=self._i2c_channel(channel).capabilities,
            clock_hz=getattr(self._i2c_channel(channel), "current_clock_hz", 400_000),
        )

    def i2c_set_clock(self, channel, rate_hz):
        from openhidbus.ohbp.i2c_channel import I2cClockResult

        self.i2c_set_clock_rates.append(rate_hz)
        self._i2c_channel(channel).current_clock_hz = rate_hz
        return I2cClockResult(0, rate_hz, self.get_i2c_info(channel))

    def i2c_transfer(self, channel, address, write, read_length, *, rate_hz=None):
        data = self._i2c_channel(channel).transfer(address, write, read_length, rate_hz=rate_hz)
        return I2cTransferResult(0, len(write), data)

    def send(
        self,
        channel,
        cmd,
        write=b"",
        read_length=0,
        *,
        target=0,
        clock_hz=None,
        read_probe=False,
        **kwargs,
    ):
        assert cmd == 0x20
        if read_probe or not write and not read_length:
            result = self.i2c_probe(channel, target, read_direction=read_probe, rate_hz=clock_hz)
        elif read_length == 0xFFFF:
            result = self.i2c_transfer_counted(
                channel,
                target,
                write,
                min(256, self._i2c.capabilities.max_read),
                rate_hz=clock_hz,
            )
        else:
            result = self.i2c_transfer(channel, target, write, read_length, rate_hz=clock_hz)
        if result.status:
            raise DeviceError(result.status, result.write_count, result.read_data)
        return result.read_data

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

    def spi_set_config(self, channel, settings):
        from openhidbus.ohbp.spi_channel import SpiConfigResult

        self.spi_set_config_values.append(settings)
        return SpiConfigResult(0, settings, self.get_spi_info(channel))

    def spi_set_clock(self, channel, ceiling_hz):
        from openhidbus.ohbp.spi_channel import SpiClockResult

        self.spi_set_clock_rates.append(ceiling_hz)
        channel_handle = self._spi_channel(channel)
        channel_handle.current_clock_hz = ceiling_hz
        info = self.get_spi_info(channel)
        actual = getattr(info, "clock_hz", ceiling_hz)
        return SpiClockResult(0, actual, info)

    def get_spi_info(self, channel):
        assert channel == 0
        if self._spi is None:
            raise ValueError("SPI channel has no valid INFO snapshot")
        return SimpleNamespace(capabilities=self._spi.capabilities)

    def close(self):
        self.close_calls += 1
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
