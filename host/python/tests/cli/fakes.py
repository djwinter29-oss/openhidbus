# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Fake HID adapter shared by CLI tests."""

from types import SimpleNamespace


class FakeAdapter:
    def __init__(self, *, i2c=None, spi=None):
        self._i2c = i2c
        self._spi = spi
        self.closed = 0
        self.selector = "adapter"
        self.identity = SimpleNamespace(i2c_count=1, spi_count=1)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    def i2c_channel(self, channel):
        assert channel == 0
        if self._i2c is None:
            raise ValueError("I2C channel is not available")
        return self._i2c

    def spi_channel(self, channel):
        assert channel == 0
        if self._spi is None:
            raise ValueError("SPI channel is not available")
        return self._spi

    def spi_info(self, channel):
        assert channel == 0
        if self._spi is None:
            raise ValueError("SPI channel has no valid INFO snapshot")
        return SimpleNamespace(capabilities=self._spi.capabilities)

    def close(self):
        self.closed += 1
