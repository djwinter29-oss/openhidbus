# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Exercise an installed distribution without hardware."""

import contextlib
import io
import sys
from importlib.metadata import version
from importlib.util import find_spec
from pathlib import Path

from cli.fakes import FakeAdapter
from i2c.fakes import FakeI2cChannel
from spi.fakes import FakeSpiChannel

import openhidbus
from openhidbus import SpiSettings
from openhidbus.cli import app
from openhidbus.ohbp._stream import I2cClock, SpiClock


def check_installed_package(target: Path) -> None:
    package = Path(openhidbus.__file__).resolve()
    if not package.is_relative_to(target):
        raise AssertionError(f"package imported from {package}, not {target}")
    if not package.with_name("py.typed").is_file():
        raise AssertionError("installed package is missing py.typed")
    if openhidbus.__version__ != version("openhidbus"):
        raise AssertionError("installed __version__ does not match package metadata")
    if find_spec("openhidbus.adapter") is not None:
        raise AssertionError("installed package still contains the separate adapter package")
    binding = "hidraw" if sys.platform == "linux" else "hid"
    if find_spec(binding) is None:
        raise AssertionError(f"installed HID binding {binding!r} is missing")


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: installed_smoke.py INSTALLED_TARGET")
    check_installed_package(Path(sys.argv[1]).resolve())
    i2c_clock = I2cClock(1, 100_000)
    if i2c_clock.encode().hex() != "01002100000000000000a0860100":
        raise AssertionError("incorrect installed I2C clock encoding")
    spi_clock = SpiClock(1, 6_000_000, 1_000_000, 8_000_000, 4_000_000)
    if spi_clock.parse_response(bytes.fromhex("0100410000000000000000093d00")) != (0, 4_000_000):
        raise AssertionError("incorrect installed SPI clock response")
    SpiSettings(0)

    i2c = FakeI2cChannel()
    adapter = FakeAdapter(i2c=i2c)
    app.open_adapter = lambda selector, **kwargs: adapter
    app.open_i2c_channel = lambda selected, channel, *, rate_hz: selected.i2c_channel(channel)
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        result = app.main(
            [
                "i2ctransfer",
                "--i2c-rate-hz",
                "100000",
                "-y",
                "0",
                "w1@0x50",
                "0x10",
                "r2",
            ],
        )
    if result != 0 or output.getvalue() != "0x00 0x01\n":
        raise AssertionError("installed I2C CLI failed")
    if i2c.calls != [(0x50, b"\x10", 2)] or i2c.closed != 1 or adapter.closed != 1:
        raise AssertionError("installed I2C CLI did not perform one combined transfer")

    i2c = FakeI2cChannel()
    adapter = FakeAdapter(i2c=i2c)
    with contextlib.redirect_stdout(io.StringIO()):
        result = app.main(
            [
                "i2cdetect",
                "--i2c-rate-hz",
                "100000",
                "-y",
                "0",
                "--start-address",
                "0x08",
                "--end-address",
                "0x09",
            ],
        )
    if result != 0 or i2c.calls != [("write_probe", 0x08), ("write_probe", 0x09)]:
        raise AssertionError("installed I2C scanner did not use explicit probes")

    spi = FakeSpiChannel()
    adapter = FakeAdapter(spi=spi)
    app.open_adapter = lambda selector, **kwargs: adapter
    app.open_spi_channel = lambda selected, channel, mask, *, no_external_selects: (
        selected.spi_channel(channel)
    )
    output, errors = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
        result = app.main(
            [
                "spidev_test",
                "-y",
                "--channel",
                "0",
                "--cs",
                "0",
                "-s",
                "500000",
                "--spi-cs-polarity-mask",
                "0",
                "--no-external-selects",
                "0",
                "-p",
                r"\x9f\x00",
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
