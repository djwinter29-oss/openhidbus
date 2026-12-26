"""Argument parsing for the command-line frontend."""

import argparse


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


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ohbp", description="OpenHIDBus I2C and SPI tools")
    parser.add_argument(
        "--backend", required=True, metavar="MODULE:FACTORY",
        help="trusted Python channel provider (no USB backend is bundled)",
    )
    commands = parser.add_subparsers(dest="family", required=True)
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
