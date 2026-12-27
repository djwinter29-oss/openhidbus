import pytest

from openhidbus.cli import app


@pytest.fixture(autouse=True)
def fake_bus_channel_factories(monkeypatch):
    monkeypatch.setattr(
        app,
        "open_i2c_channel",
        lambda adapter, channel: adapter.i2c_channel(channel),
    )
    monkeypatch.setattr(
        app,
        "open_spi_channel",
        lambda adapter, channel, mask: adapter.spi_channel(channel),
    )
