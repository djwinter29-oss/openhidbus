"""Exercise an installed distribution without a native HID dependency."""

import contextlib
import io
from pathlib import Path
import sys

import openhidbus
from openhidbus import I2cClock, SMBus, SpiClock, SpiDev, open_simulator
from openhidbus.cli import app

from cli.fakes import FakeAdapter
from i2c.fakes import FakeI2cChannel
from spi.fakes import FakeSpiChannel


def main() -> None:
    if len(sys.argv) not in (2, 3):
        raise SystemExit("usage: installed_smoke.py INSTALLED_TARGET [SIMULATOR_PORT]")
    target = Path(sys.argv[1]).resolve()
    package = Path(openhidbus.__file__).resolve()
    if not package.is_relative_to(target):
        raise AssertionError(f"package imported from {package}, not {target}")
    if not package.with_name("py.typed").is_file():
        raise AssertionError("installed package is missing py.typed")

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
    app.open_adapter = lambda selector: adapter
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        result = app.main(["i2ctransfer", "-y", "0", "w1@0x50", "0x10", "r2"])
    if result != 0 or output.getvalue() != "0x00 0x01\n":
        raise AssertionError("installed I2C CLI failed")
    if i2c.calls != [(0x50, b"\x10", 2)] or i2c.closed != 1 or adapter.closed != 1:
        raise AssertionError("installed I2C CLI did not perform one combined transfer")

    i2c = FakeI2cChannel()
    adapter = FakeAdapter(i2c=i2c)
    ports = []
    app.open_simulator = lambda port: ports.append(port) or adapter
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        result = app.main(["i2cget", "--simulator", "12345", "-y", "0", "0x50", "0x10"])
    if result != 0 or output.getvalue() != "0x00\n" or ports != [12345]:
        raise AssertionError("installed simulator selection failed")

    spi = FakeSpiChannel()
    adapter = FakeAdapter(spi=spi)
    app.open_adapter = lambda selector: adapter
    output, errors = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
        result = app.main(
            ["spidev_test", "--channel", "0", "--cs", "0", "-s", "500000", "-p", r"\x9f\x00"]
        )
    if result != 0 or output.getvalue() != "0001\n" or "clock_hz: 500000" not in errors.getvalue():
        raise AssertionError("installed SPI CLI failed")
    if len(spi.calls) != 1 or spi.calls[0][-2:] != (b"\x9f\x00", 2):
        raise AssertionError("installed SPI CLI did not perform one exchange")
    if spi.closed != 1 or adapter.closed != 1:
        raise AssertionError("installed SPI CLI did not close its resources")

    if len(sys.argv) == 3:
        with open_simulator(int(sys.argv[2])) as simulator:
            with SMBus(simulator.i2c_channel(0)) as bus:
                bus.write_byte_data(0x50, 0x10, 0xAB)
                if bus.read_byte_data(0x50, 0x10) != 0xAB:
                    raise AssertionError("installed simulator I2C transaction failed")
            with SpiDev(simulator.spi_channel(0), 0) as device:
                device.max_speed_hz = 500_000
                if device.xfer2([0x9F, 0]) != [0x9F, 0]:
                    raise AssertionError("installed simulator SPI transaction failed")


if __name__ == "__main__":
    main()
