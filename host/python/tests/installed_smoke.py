"""Exercise an installed distribution without a native HID dependency."""

import contextlib
import io
import sys
from pathlib import Path

from cli.fakes import FakeAdapter
from i2c.fakes import FakeI2cChannel
from spi.fakes import FakeSpiChannel

import openhidbus
from openhidbus import I2cClock, SpiClock
from openhidbus.cli import app
from openhidbus.codecs import DeviceIdentity
from openhidbus.i2c.hid import open_i2c_channel as legacy_open_i2c_channel
from openhidbus.i2c.host_channel import open_i2c_channel
from openhidbus.session import HidSession, open_session
from openhidbus.spi.hid import open_spi_channel as legacy_open_spi_channel
from openhidbus.spi.host_channel import open_spi_channel
from openhidbus.transport.protocol import DeviceIdentity as LegacyDeviceIdentity
from openhidbus.transport.session import HidSession as LegacyHidSession
from openhidbus.transport.session import open_session as legacy_open_session


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: installed_smoke.py INSTALLED_TARGET")
    target = Path(sys.argv[1]).resolve()
    package = Path(openhidbus.__file__).resolve()
    if not package.is_relative_to(target):
        raise AssertionError(f"package imported from {package}, not {target}")
    if not package.with_name("py.typed").is_file():
        raise AssertionError("installed package is missing py.typed")
    if DeviceIdentity is not LegacyDeviceIdentity:
        raise AssertionError("legacy and current codec imports differ")
    if (
        HidSession is not LegacyHidSession
        or open_session is not legacy_open_session
        or open_i2c_channel is not legacy_open_i2c_channel
        or open_spi_channel is not legacy_open_spi_channel
    ):
        raise AssertionError("legacy and current host imports differ")

    i2c_clock = I2cClock(1, 100_000)
    if i2c_clock.encode().hex() != "01002100000000000000a0860100":
        raise AssertionError("incorrect installed I2C clock encoding")
    spi_clock = SpiClock(1, 6_000_000, 1_000_000, 8_000_000, 4_000_000)
    if spi_clock.parse_response(bytes.fromhex("0100410000000000000000093d00")) != (
        0, 4_000_000
    ):
        raise AssertionError("incorrect installed SPI clock response")

    i2c = FakeI2cChannel()
    adapter = FakeAdapter(i2c=i2c)
    app.open_adapter = lambda selector, **kwargs: adapter
    app.open_i2c_channel = lambda selected, channel: selected.i2c_channel(channel)
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        result = app.main(
            ["i2ctransfer", "--reset-usb-on-start", "-y", "0", "w1@0x50", "0x10", "r2"],
        )
    if result != 0 or output.getvalue() != "0x00 0x01\n":
        raise AssertionError("installed I2C CLI failed")
    if i2c.calls != [(0x50, b"\x10", 2)] or i2c.closed != 1 or adapter.closed != 1:
        raise AssertionError("installed I2C CLI did not perform one combined transfer")

    spi = FakeSpiChannel()
    adapter = FakeAdapter(spi=spi)
    app.open_adapter = lambda selector, **kwargs: adapter
    app.open_spi_channel = (
        lambda selected, channel, mask: selected.spi_channel(channel)
    )
    output, errors = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
        result = app.main(
            [
                "spidev_test", "--reset-usb-on-start",
                "--channel", "0", "--cs", "0", "-s", "500000",
                "-p", r"\x9f\x00",
            ]
        )
    if result != 0 or output.getvalue() != "0001\n" or "clock_hz: 500000" not in errors.getvalue():
        raise AssertionError("installed SPI CLI failed")
    if len(spi.calls) != 1 or spi.calls[0][-2:] != (b"\x9f\x00", 2):
        raise AssertionError("installed SPI CLI did not perform one exchange")
    if spi.closed != 1 or adapter.closed != 1:
        raise AssertionError("installed SPI CLI did not close its resources")


if __name__ == "__main__":
    main()
