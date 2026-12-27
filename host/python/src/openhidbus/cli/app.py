"""Command-line frontend; all bus operations use the host library."""

import sys
from collections.abc import Sequence

from ..errors import CompletionUnknownError, DeviceError, OpenHidBusError, TransportError
from ..i2c import SMBus
from ..spi import SpiDev
from ..spi.channel import SpiChannel
from ..transport.hidapi import open_adapter
from .arguments import _parser
from .i2c_tools import _execute, _prepare


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if not 0 <= args.channel <= 15:
        print("ohbp: channel must be between 0 and 15", file=sys.stderr)
        return 2
    try:
        if args.family in ("i2cget", "i2cset", "i2ctransfer"):
            request = _prepare(args)
            if not args.yes:
                print("WARNING: This operation may alter the selected I2C device. Continue? [y/N] ", end="", file=sys.stderr, flush=True)
                if sys.stdin.readline().strip().lower() not in ("y", "yes"):
                    print("Aborted.", file=sys.stderr)
                    return 1
            with open_adapter(args.device) as adapter:
                with SMBus(adapter.i2c_channel(args.channel)) as bus:
                    output = _execute(request, bus)
                    if output is not None:
                        print(output)
        elif args.family == "i2c":
            with open_adapter(args.device) as adapter:
                with SMBus(adapter.i2c_channel(args.channel)) as bus:
                    if args.operation == "read":
                        print(bus.read(args.address, args.length).hex())
                    elif args.operation == "write":
                        bus.write(args.address, args.data)
                    else:
                        print(bus.write_read(args.address, args.data, args.length).hex())
        else:
            if args.family == "spidev_test":
                if args.bpw != 8:
                    raise ValueError("only 8-bit SPI words are supported")
                if args.delay != 0 or args.word_delay != 0:
                    raise ValueError("SPI delays are not supported")
                if args.mode is not None and (args.cpha or args.cpol):
                    raise ValueError("--mode cannot be combined with --cpha or --cpol")
                if args.mode is None:
                    args.mode = 2 * args.cpol + args.cpha
                if not 0 <= args.mode <= 3:
                    raise ValueError("SPI mode must be between 0 and 3")
            with open_adapter(args.device) as adapter:
                channel: SpiChannel = adapter.spi_channel(args.channel)
                try:
                    spi = SpiDev(channel, args.cs)
                except ValueError:
                    channel.close()
                    raise
                with spi:
                    spi.mode = args.mode
                    spi.max_speed_hz = args.max_speed
                    spi.lsbfirst = args.lsb_first
                    spi.cshigh = args.cs_high
                    received = spi.xfer2(args.tx)
                    if args.family == "spidev_test" and args.verbose:
                        print(f"TX | {args.tx.hex(' ').upper()}")
                        print(f"RX | {bytes(received).hex(' ').upper()}")
                    else:
                        print(bytes(received).hex())
                    print(f"clock_hz: {spi.committed_speed_hz}", file=sys.stderr)
    except CompletionUnknownError as exc:
        print(f"ohbp: completion unknown: {exc}", file=sys.stderr)
        return 1
    except DeviceError as exc:
        print(
            f"ohbp: device error: {exc} (write count {exc.write_count}, "
            f"read count {len(exc.read_data)})",
            file=sys.stderr,
        )
        return 1
    except TransportError as exc:
        print(f"ohbp: transport error: {exc}", file=sys.stderr)
        return 1
    except (OpenHidBusError, ValueError, OSError) as exc:
        print(f"ohbp: {exc}", file=sys.stderr)
        return 1
    return 0
