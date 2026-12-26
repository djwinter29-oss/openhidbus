"""Argument parsing for the command-line frontend."""

import argparse
import os


def _number(value: str) -> int:
    try:
        return int(value, 0)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected an integer, e.g. 0x50") from exc


def _hex_bytes(value: str) -> bytes:
    try:
        data = bytes.fromhex(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected hexadecimal bytes") from exc
    if not data:
        raise argparse.ArgumentTypeError("data must not be empty")
    return data


def _spi_payload(value: str) -> bytes:
    source = os.fsencode(value)
    result = bytearray()
    index = 0
    while index < len(source):
        if source[index:index + 2] == b"\\x":
            digits = source[index + 2:index + 4]
            if len(digits) != 2 or any(byte not in b"0123456789abcdefABCDEF" for byte in digits):
                raise argparse.ArgumentTypeError("invalid SPI hexadecimal escape")
            result.append(int(digits, 16))
            index += 4
        else:
            result.append(source[index])
            index += 1
    if not result:
        raise argparse.ArgumentTypeError("SPI data must not be empty")
    return bytes(result)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ohbp", description="OpenHIDBus I2C and SPI tools")
    parser.add_argument(
        "--backend", required=True, metavar="MODULE:FACTORY",
        help="trusted Python channel provider (no USB backend is bundled)",
    )
    commands = parser.add_subparsers(dest="family", required=True)
    for name in ("i2cget", "i2cset", "i2ctransfer"):
        tool = commands.add_parser(name, help=f"{name}-style I2C operation")
        tool.add_argument("--device", required=True, help="provider-specific adapter selector")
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
            tool.add_argument("descriptors", nargs="+", metavar="DESC|DATA")
    i2c = commands.add_parser("i2c")
    operations = i2c.add_subparsers(dest="operation", required=True)
    for operation in ("read", "write", "write-read"):
        command = operations.add_parser(operation)
        command.add_argument("--device", required=True, help="provider-specific adapter selector")
        command.add_argument("--channel", type=_number, required=True, help="I2C channel number")
        command.add_argument("--address", type=_number, required=True, help="7-bit target address")
        if operation != "write":
            command.add_argument("--length", type=_number, required=True)
        if operation != "read":
            command.add_argument("--data", type=_hex_bytes, required=True, help="hexadecimal bytes")
    spidev = commands.add_parser("spidev_test", help="spidev_test-style full-duplex exchange")
    spidev.add_argument("-D", "--device", required=True, help="provider-specific adapter selector")
    spidev.add_argument("--channel", type=_number, required=True, help="OHBP SPI channel number")
    spidev.add_argument("--cs", type=_number, required=True, help="chip-select number")
    spidev.add_argument("-s", "--speed", dest="max_speed", type=_number, required=True, help="clock ceiling in Hz")
    spidev.add_argument("-p", dest="tx", type=_spi_payload, required=True, help=r"data, with optional \xHH escapes")
    spidev.add_argument("--mode", type=_number, help="SPI mode 0 to 3 (alternative to -H/-O)")
    spidev.add_argument("-H", "--cpha", action="store_true", help="set clock phase")
    spidev.add_argument("-O", "--cpol", action="store_true", help="set clock polarity")
    spidev.add_argument("-L", "--lsb", dest="lsb_first", action="store_true", help="least-significant bit first")
    spidev.add_argument("-C", "--cs-high", dest="cs_high", action="store_true", help="expect active-high chip select")
    spidev.add_argument("-b", "--bpw", type=_number, default=8, help="bits per word (only 8 supported)")
    spidev.add_argument("-d", "--delay", type=_number, default=0, help="delay in microseconds (only 0 supported)")
    spidev.add_argument("-w", "--word-delay", type=_number, default=0, help="word delay in microseconds (only 0 supported)")
    spidev.add_argument("-v", "--verbose", action="store_true", help="show transmitted and received bytes")
    spi = commands.add_parser("spi")
    spi_operations = spi.add_subparsers(dest="operation", required=True)
    transfer = spi_operations.add_parser("transfer", help="full-duplex SPI exchange")
    transfer.add_argument("--device", required=True, help="provider-specific adapter selector")
    transfer.add_argument("--channel", type=_number, required=True, help="SPI channel number")
    transfer.add_argument("--cs", type=_number, required=True, help="chip-select number")
    transfer.add_argument("--mode", type=_number, required=True, help="SPI mode 0 to 3")
    transfer.add_argument("--max-speed", type=_number, required=True, help="clock ceiling in Hz")
    transfer.add_argument("--tx", type=_hex_bytes, required=True, help="hexadecimal bytes to exchange")
    transfer.add_argument("--lsb-first", action="store_true", help="transmit least-significant bit first")
    transfer.add_argument("--cs-high", action="store_true", help="expect active-high chip select")
    return parser
