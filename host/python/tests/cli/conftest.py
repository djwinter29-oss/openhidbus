# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

import pytest

from openhidbus.cli import app


@pytest.fixture(autouse=True)
def fake_bus_channel_factories(monkeypatch):
    monkeypatch.setattr(
        app,
        "open_i2c_channel",
        lambda adapter, channel, *, rate_hz: adapter.i2c_channel(channel),
    )
    monkeypatch.setattr(
        app,
        "open_spi_channel",
        lambda adapter, channel, mask, *, no_external_selects: adapter.spi_channel(channel),
    )
