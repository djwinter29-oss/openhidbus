# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Argument parsing for the command-line frontend."""

import argparse
import math

from openhidbus import __version__


class _StoreOnce(argparse.Action):
    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: object,
        option_string: str | None = None,
    ) -> None:
        if option_string is not None:
            used = vars(namespace).setdefault("_used_options", set())
            if self.dest in used:
                raise argparse.ArgumentError(self, "option may only be specified once")
            used.add(self.dest)
        setattr(namespace, self.dest, values)


class _StoreTrueOnce(_StoreOnce):
    def __init__(
        self,
        option_strings: list[str],
        dest: str,
        default: bool = False,
        required: bool = False,
        help: str | None = None,
    ) -> None:
        super().__init__(
            option_strings, dest, nargs=0, default=default, required=required, help=help
        )

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: object,
        option_string: str | None = None,
    ) -> None:
        super().__call__(parser, namespace, True, option_string)


def _single_options(parser: argparse.ArgumentParser) -> None:
    parser.register("action", "store", _StoreOnce)
    parser.register("action", "store_true", _StoreTrueOnce)


def _common_bus_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", help="explicit JSON configuration file")
    parser.add_argument(
        "--confirm-board",
        action="store_true",
        help="confirm that the connected board matches saved settings",
    )
    parser.add_argument(
        "--no-external-selects",
        action="append",
        type=_number,
        default=[],
        metavar="CHANNEL",
        help="declare that CHANNEL has no external selects",
    )


def _number(value: str) -> int:
    try:
        return int(value, 0)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected an integer, e.g. 0x50") from exc


def _selector(value: str) -> str:
    if not value or "\0" in value:
        raise argparse.ArgumentTypeError("expected a nonempty HID path")
    return value


def _seconds(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected a number of seconds") from exc
    if not math.isfinite(seconds) or not 0 < seconds <= 60:
        raise argparse.ArgumentTypeError("timeout must be greater than 0 and at most 60 s")
    return seconds


def _spi_payload(value: str) -> bytes:
    result = bytearray()
    index = 0
    while index < len(value):
        if value[index : index + 2] == "\\x":
            digits = value[index + 2 : index + 4]
            if len(digits) != 2 or any(char not in "0123456789abcdefABCDEF" for char in digits):
                raise argparse.ArgumentTypeError("invalid SPI hexadecimal escape")
            result.append(int(digits, 16))
            index += 4
        else:
            try:
                result.extend(value[index].encode("utf-8"))
            except UnicodeEncodeError as exc:
                raise argparse.ArgumentTypeError("SPI payload must be valid Unicode") from exc
            index += 1
    if not result:
        raise argparse.ArgumentTypeError("SPI data must not be empty")
    return bytes(result)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ohbp", description="OpenHIDBus I2C and SPI tools")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="family", required=True)
    device = commands.add_parser("device", help="inspect an OHBP adapter")
    device_commands = device.add_subparsers(dest="device_command", required=True)
    device_commands.add_parser("list", help="list candidate OHBP adapter selectors")
    info = device_commands.add_parser("info", help="read adapter identity and channel INFO")
    _single_options(info)
    info.add_argument(
        "--device",
        type=_selector,
        help="HID path selector; omit only when one OHBP adapter is present",
    )
    reset = device_commands.add_parser(
        "reset",
        help="reboot the adapter with one System Reset request",
        description=(
            "Request one firmware System Reset. The adapter interrupts every channel, "
            "reboots and re-enumerates on USB; the command waits for it to return."
        ),
    )
    _single_options(reset)
    reset.add_argument(
        "--device",
        type=_selector,
        help="HID path selector; omit only when one OHBP adapter is present",
    )
    reset.add_argument(
        "--timeout",
        type=_seconds,
        default=5.0,
        help="seconds to wait for the adapter to return (default: 5)",
    )
    reset.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="confirm that the board-wide reset is safe and no earlier reset is pending",
    )
    for name in ("i2cget", "i2cset", "i2ctransfer"):
        tool = commands.add_parser(
            name,
            help=f"{name}-style I2C operation",
        )
        _single_options(tool)
        _common_bus_options(tool)
        tool.add_argument(
            "--device",
            type=_selector,
            help="HID path selector; omit only when one OHBP adapter is present",
        )
        tool.add_argument(
            "--i2c-rate-hz",
            action="store",
            type=_number,
            help="intended I2C clock in Hz (default: current INFO clock)",
        )
        tool.add_argument("-y", dest="yes", action="store_true", help="skip confirmation")
        tool.add_argument("channel", type=_number, metavar="I2CBUS", help="OHBP I2C channel number")
        if name != "i2ctransfer":
            tool.add_argument("address", type=_number, metavar="CHIP-ADDRESS")
            if name == "i2cget":
                tool.add_argument("register", type=_number, nargs="?", metavar="DATA-ADDRESS")
                tool.add_argument("mode", nargs="?", default="b", metavar="MODE")
                tool.add_argument("length", type=_number, nargs="?", metavar="LENGTH")
            else:
                tool.add_argument("register", type=_number, metavar="DATA-ADDRESS")
                tool.add_argument("values", nargs="*", metavar="VALUE|MODE")
        else:
            tool.add_argument(
                "descriptors",
                nargs="+",
                metavar="DESC|DATA",
                help="one message, or a write then a read to the same address; "
                "each OHBP request is one I2C transaction",
            )
    detect = commands.add_parser(
        "i2cdetect",
        help="scan I2C addresses with explicit probes",
    )
    _single_options(detect)
    _common_bus_options(detect)
    detect.add_argument(
        "--device",
        type=_selector,
        help="HID path selector; omit only when one OHBP adapter is present",
    )
    detect.add_argument(
        "--i2c-rate-hz",
        action="store",
        type=_number,
        help="intended I2C clock in Hz (default: current INFO clock)",
    )
    detect.add_argument("-y", dest="yes", action="store_true", help="skip confirmation")
    detect.add_argument(
        "--probe-mode",
        choices=("write", "read"),
        default="write",
        help="address probe direction (read probes can leave a target holding the bus)",
    )
    detect.add_argument(
        "--start-address", type=_number, default=0x08, help="first 7-bit address (default: 0x08)"
    )
    detect.add_argument(
        "--end-address", type=_number, default=0x77, help="last 7-bit address (default: 0x77)"
    )
    detect.add_argument("channel", type=_number, metavar="I2CBUS", help="OHBP I2C channel number")
    spidev = commands.add_parser(
        "spidev_test",
        help="spidev_test-style full-duplex exchange",
    )
    _single_options(spidev)
    _common_bus_options(spidev)
    spidev.add_argument(
        "-D",
        "--device",
        type=_selector,
        help="HID path selector; omit only when one OHBP adapter is present",
    )
    spidev.add_argument(
        "--spi-cs-polarity-mask",
        type=_number,
        help="trusted board-wide active-high select mask",
    )
    spidev.add_argument("--channel", type=_number, required=True, help="OHBP SPI channel number")
    spidev.add_argument("--cs", type=_number, required=True, help="chip-select number")
    spidev.add_argument(
        "-s",
        "--speed",
        dest="max_speed",
        action="store",
        type=_number,
        help="clock ceiling in Hz (default: current INFO clock)",
    )
    spidev.add_argument(
        "-p", dest="tx", type=_spi_payload, required=True, help=r"data, with optional \xHH escapes"
    )
    spidev.add_argument("--mode", type=_number, help="SPI mode 0 to 3 (alternative to -H/-O)")
    spidev.add_argument("-H", "--cpha", action="store_true", help="set clock phase")
    spidev.add_argument("-O", "--cpol", action="store_true", help="set clock polarity")
    spidev.add_argument(
        "-L", "--lsb", dest="lsb_first", action="store_true", help="least-significant bit first"
    )
    spidev.add_argument(
        "-C",
        "--cs-high",
        dest="cs_high",
        action="store_true",
        help="expect active-high chip select",
    )
    spidev.add_argument(
        "-b", "--bpw", type=_number, default=8, help="bits per word (only 8 supported)"
    )
    spidev.add_argument(
        "-d", "--delay", type=_number, default=0, help="delay in microseconds (only 0 supported)"
    )
    spidev.add_argument(
        "-w",
        "--word-delay",
        type=_number,
        default=0,
        help="word delay in microseconds (only 0 supported)",
    )
    spidev.add_argument(
        "-v", "--verbose", action="store_true", help="show transmitted and received bytes"
    )
    spidev.add_argument("-y", "--yes", dest="yes", action="store_true", help="skip confirmation")
    return parser
