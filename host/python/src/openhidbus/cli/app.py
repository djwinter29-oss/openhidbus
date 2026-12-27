"""Command-line frontend; all bus operations use the host library."""

import sys
from collections.abc import Sequence
from contextlib import AbstractContextManager, nullcontext

from openhidbus.adapter import HidAdapter, open_adapter
from openhidbus.cli.arguments import _parser
from openhidbus.cli.i2c_tools import (
    _execute,
    _format_scan_table,
    _prepare,
    _scan_addresses,
    _ScanState,
)
from openhidbus.errors import (
    CompletionUnknownError,
    DeviceError,
    OpenHidBusError,
    TransportError,
    UnsupportedOperationError,
    _cleanup_preserving_error,
)
from openhidbus.i2c import SMBus, open_i2c_channel
from openhidbus.spi import SpiDev, open_spi_channel
from openhidbus.spi.channel import SpiChannel


def _report_error(message: str, exc: BaseException) -> None:
    print(f"ohbp: {message}", file=sys.stderr)
    for error in getattr(exc, "cleanup_errors", ()):
        print(f"ohbp: cleanup failed ({type(error).__name__})", file=sys.stderr)


def _report_scan(scan: _ScanState | None) -> None:
    if scan is None:
        return
    if not scan.complete:
        print("ohbp: scan incomplete; ?? marks addresses not tested", file=sys.stderr)
    else:
        print(f"Address scan ({scan.probe_mode}-direction probes):")
    print(_format_scan_table(scan))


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


def main(
    argv: Sequence[str] | None = None, *, _adapter: HidAdapter | None = None
) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.family != "device" and not 0 <= args.channel <= 15:
        print("ohbp: channel must be between 0 and 15", file=sys.stderr)
        return 2
    scan: _ScanState | None = None

    def adapter_context(
        selector: str | None,
        *,
        reset_usb_on_start: bool = False,
    ) -> AbstractContextManager[HidAdapter]:
        if _adapter is not None:
            if selector is not None and selector != _adapter.selector:
                raise ValueError("requested adapter does not match the opened adapter")
            return nullcontext(_adapter)
        return open_adapter(
            selector,
            reset_usb_on_start=reset_usb_on_start,
        )

    try:
        if args.family == "device":
            with adapter_context(args.device) as adapter:
                _print_device_info(adapter)
        elif args.family == "i2cdetect":
            if not 0x08 <= args.start_address <= 0x77:
                raise ValueError("start address must be between 0x08 and 0x77")
            if not 0x08 <= args.end_address <= 0x77:
                raise ValueError("end address must be between 0x08 and 0x77")
            if args.start_address > args.end_address:
                raise ValueError("start address must not exceed end address")
            if not args.reset_usb_on_start:
                raise ValueError(
                    "bus I/O requires --reset-usb-on-start to establish a fresh session"
                )
            if not args.yes:
                mode_warning = (
                    " Read-direction probes can leave a target holding SDA low."
                    if args.probe_mode == "read"
                    else ""
                )
                print(
                    "WARNING: scanning sends one address probe to each selected "
                    "I2C address; targets may react, and ACK does not identify a "
                    "device." + mode_warning +
                    " USB reset interrupts every adapter interface. Continue? [y/N] ",
                    end="",
                    file=sys.stderr,
                    flush=True,
                )
                if sys.stdin.readline().strip().lower() not in ("y", "yes"):
                    print("Aborted.", file=sys.stderr)
                    return 1
            with adapter_context(
                args.device, reset_usb_on_start=True
            ) as adapter:
                i2c_channel = open_i2c_channel(adapter, args.channel)
                with SMBus(i2c_channel) as bus:
                    supported = (
                        i2c_channel.capabilities.probe
                        if args.probe_mode == "write"
                        else i2c_channel.capabilities.read_direction_probe
                    )
                    if not supported:
                        raise UnsupportedOperationError(
                            f"{args.probe_mode}-direction address probes are not supported"
                        )
                    scan = _ScanState(
                        args.start_address, args.end_address, args.probe_mode
                    )
                    _scan_addresses(bus, scan)
                    scan.complete = True
            _report_scan(scan)
            scan = None
        elif args.family in ("i2cget", "i2cset", "i2ctransfer"):
            request = _prepare(args)
            if not args.reset_usb_on_start:
                raise ValueError(
                    "bus I/O requires --reset-usb-on-start to establish a fresh session"
                )
            if not args.yes:
                print(
                    "WARNING: USB reset interrupts every adapter interface; "
                    "the operation may alter the selected I2C device. Continue? [y/N] ",
                    end="",
                    file=sys.stderr,
                    flush=True,
                )
                if sys.stdin.readline().strip().lower() not in ("y", "yes"):
                    print("Aborted.", file=sys.stderr)
                    return 1
            with adapter_context(
                args.device, reset_usb_on_start=True
            ) as adapter:
                with SMBus(open_i2c_channel(adapter, args.channel)) as bus:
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
            if not args.reset_usb_on_start:
                raise ValueError(
                    "bus I/O requires --reset-usb-on-start to establish a fresh session"
                )
            if not 0 <= args.spi_cs_polarity_mask <= 0xFF:
                raise ValueError("SPI chip-select polarity mask must be between 0 and 0xff")
            with adapter_context(
                args.device,
                reset_usb_on_start=True,
            ) as adapter:
                channel: SpiChannel = open_spi_channel(
                    adapter, args.channel, args.spi_cs_polarity_mask
                )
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
        _report_scan(scan)
        _report_error(f"completion unknown: {exc}", exc)
        return 1
    except DeviceError as exc:
        _report_scan(scan)
        _report_error(
            f"device error: {exc} (write count {exc.write_count}, "
            f"read count {len(exc.read_data)})",
            exc,
        )
        return 1
    except TransportError as exc:
        _report_scan(scan)
        _report_error(f"transport error: {exc}", exc)
        return 1
    except (OpenHidBusError, ValueError, OSError) as exc:
        _report_scan(scan)
        _report_error(str(exc), exc)
        return 1
    return 0
