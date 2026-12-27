"""Command-line frontend; all bus operations use the host library."""

import sys
from collections.abc import Sequence

from ..errors import (
    CompletionUnknownError,
    DeviceError,
    OpenHidBusError,
    TransportError,
    _cleanup_preserving_error,
)
from ..i2c import SMBus
from ..spi import SpiDev
from ..spi.channel import SpiChannel
from ..transport.hidapi import HidAdapter, open_adapter
from ..transport.simulator import open_simulator
from .arguments import _parser
from .i2c_tools import _execute, _prepare


def _report_error(message: str, exc: BaseException) -> None:
    print(f"ohbp: {message}", file=sys.stderr)
    for error in getattr(exc, "cleanup_errors", ()):
        print(f"ohbp: cleanup failed ({type(error).__name__})", file=sys.stderr)


def _print_device_info(adapter: HidAdapter) -> None:
    identity = adapter.identity
    version = identity.firmware_version
    print(f"adapter: {adapter.selector}")
    print(f"board: {identity.board_name or 'unavailable'}")
    print(f"mcu: {identity.mcu_name or 'unavailable'}")
    print(f"firmware: {'.'.join(map(str, version)) if version else 'unavailable'}")
    print("protocol: 1")
    print(f"session_id: {identity.session_id}")
    print(f"I2C channels: {identity.i2c_count}")
    print(f"SPI channels: {identity.spi_count}")
    for channel, (info_id, data_id) in enumerate(identity.i2c_report_ids()):
        try:
            info = adapter.i2c_info(channel)
        except ValueError:
            print(f"I2C {channel}: unavailable (invalid INFO)")
            continue
        caps = info.capabilities
        print(f"I2C {channel}: INFO 0x{info_id:02x}, data 0x{data_id:02x}")
        print(f"  state: {info.state}; clock_hz: {info.clock_hz}; topology: 1")
        print(f"  max_write: {caps.max_write}; max_read: {caps.max_read}; "
              f"max_message_size: {caps.max_message_size}")
        print(f"  write_read: {caps.write_read}; ten_bit: {info.ten_bit}; "
              f"probe: {caps.probe}; count_prefixed_read: {caps.count_prefixed_read}; "
              f"read_direction_probe: {caps.read_direction_probe}")
        print(f"  stretch_ms: {info.stretch_ms}; operation_ms: {info.operation_ms}")
    for channel, (info_id, data_id) in enumerate(identity.spi_report_ids()):
        try:
            spi_info = adapter.spi_info(channel)
        except ValueError:
            print(f"SPI {channel}: unavailable (invalid INFO)")
            continue
        spi_caps = spi_info.capabilities
        print(f"SPI {channel}: INFO 0x{info_id:02x}, data 0x{data_id:02x}")
        print(f"  state: {spi_info.state}; clock_hz: {spi_info.clock_hz}; "
              f"min_hz: {spi_caps.min_hz}; max_hz: {spi_caps.max_hz}")
        print(f"  max_write: {spi_caps.max_write}; max_read: {spi_caps.max_read}; "
              f"max_exchange: {spi_caps.max_exchange}; "
              f"max_message_size: {spi_caps.max_message_size}")
        print(f"  modes_mask: 0x{spi_caps.modes:x}; lsb_first: {spi_caps.lsb_first}; "
              f"cs_count: {spi_caps.cs_count}; cs_polarity_mask: 0x{spi_caps.cs_high:02x}")
        print(f"  settings: 0x{spi_info.settings:02x}; "
              f"config_features: 0x{spi_info.config_features:02x}; "
              f"word_delay_us: {spi_info.word_delay_us}; "
              f"post_transfer_delay_us: {spi_info.post_transfer_delay_us}; "
              f"operation_ms: {spi_info.operation_ms}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.family != "device" and not 0 <= args.channel <= 15:
        print("ohbp: channel must be between 0 and 15", file=sys.stderr)
        return 2
    try:
        if args.family == "device":
            with open_adapter(args.device) as adapter:
                _print_device_info(adapter)
        elif args.family in ("i2cget", "i2cset", "i2ctransfer"):
            request = _prepare(args)
            if not args.yes:
                print("WARNING: This operation may alter the selected I2C device. Continue? [y/N] ", end="", file=sys.stderr, flush=True)
                if sys.stdin.readline().strip().lower() not in ("y", "yes"):
                    print("Aborted.", file=sys.stderr)
                    return 1
            with (open_simulator(args.simulator) if args.simulator is not None
                  else open_adapter(args.device)) as adapter:
                with SMBus(adapter.i2c_channel(args.channel)) as bus:
                    output = _execute(request, bus)
                    if output is not None:
                        print(output)
        else:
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
            with (open_simulator(args.simulator) if args.simulator is not None
                  else open_adapter(args.device)) as adapter:
                channel: SpiChannel = adapter.spi_channel(args.channel)
                try:
                    spi = SpiDev(channel, args.cs)
                except ValueError as exc:
                    _cleanup_preserving_error(channel.close, exc)
                    raise
                with spi:
                    spi.mode = args.mode
                    spi.max_speed_hz = args.max_speed
                    spi.lsbfirst = args.lsb_first
                    spi.cshigh = args.cs_high
                    received = spi.xfer2(args.tx)
                    if args.verbose:
                        print(f"TX | {args.tx.hex(' ').upper()}")
                        print(f"RX | {bytes(received).hex(' ').upper()}")
                    else:
                        print(bytes(received).hex())
                    print(f"clock_hz: {spi.committed_speed_hz}", file=sys.stderr)
    except CompletionUnknownError as exc:
        _report_error(f"completion unknown: {exc}", exc)
        return 1
    except DeviceError as exc:
        _report_error(
            f"device error: {exc} (write count {exc.write_count}, "
            f"read count {len(exc.read_data)})",
            exc,
        )
        return 1
    except TransportError as exc:
        _report_error(f"transport error: {exc}", exc)
        return 1
    except (OpenHidBusError, ValueError, OSError) as exc:
        _report_error(str(exc), exc)
        return 1
    return 0
