"""Command-line frontend; all bus operations use the host library."""

import argparse
import sys
from collections.abc import Sequence

from openhidbus.adapter import HidAdapter, discover_adapters, open_adapter
from openhidbus.cli.arguments import _parser
from openhidbus.cli.i2c_tools import (
    _execute,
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
from openhidbus.i2c import I2cInfo, SMBus, open_i2c_channel
from openhidbus.spi import SpiDev, SpiInfo, open_spi_channel
from openhidbus.spi.channel import SpiChannel

_DEVICE_STATUS_NAMES = {
    0x01: "MALFORMED",
    0x03: "UNKNOWN_COMMAND",
    0x04: "UNSUPPORTED",
    0x05: "INVALID",
    0x06: "LIMIT",
    0x07: "BUS_BUSY",
    0x08: "DUPLICATE",
    0x09: "RESOURCE_BUSY",
    0x0A: "CONTROLLER_INHIBITED",
    0x0B: "CLOCK_NOT_SET",
    0x10: "ADDRESS_NACK",
    0x11: "DATA_NACK",
    0x12: "ARBITRATION_LOST",
    0x13: "BUS_TIMEOUT",
    0x14: "BUS_ERROR",
    0x15: "INTERNAL",
    0x16: "COUNT_ERROR",
}


def _report_error(message: str, exc: BaseException) -> None:
    print(f"ohbp: {message}", file=sys.stderr)
    info = getattr(exc, "channel_info", None)
    if isinstance(info, (I2cInfo, SpiInfo)):
        states = {0: "ready", 1: "inhibited", 2: "resetting", 3: "clock not set"}
        print(f"ohbp: channel state: {states.get(info.state, 'invalid')}", file=sys.stderr)
    elif info is not None:
        print("ohbp: status check returned an invalid snapshot", file=sys.stderr)
    for error in getattr(exc, "cleanup_errors", ()):
        action = "status check" if getattr(error, "_ohbp_status_check_failure", False) else "cleanup"
        print(f"ohbp: {action} failed ({type(error).__name__})", file=sys.stderr)


class _ScanOutput:
    def __init__(self, scan: _ScanState) -> None:
        self.scan = scan
        self.next_address = 0
        self.row_started = False
        print("     " + "  ".join(f"{column:x}" for column in range(16)), flush=True)
        self._write_until(scan.start_address)
        self._start_row()

    def _start_row(self) -> None:
        if self.next_address < 0x80 and not self.row_started:
            print(f"{self.next_address:02x}:", end="", flush=True)
            self.row_started = True

    def _write_until(self, end: int) -> None:
        while self.next_address < end:
            address = self.next_address
            self._start_row()
            if not self.scan.start_address <= address <= self.scan.end_address:
                cell = "  "
            elif address not in self.scan.checked:
                cell = "??"
            elif address in self.scan.found:
                cell = f"{address:02x}"
            else:
                cell = "--"
            print(f" {cell}", end="", flush=True)
            self.next_address += 1
            if self.next_address % 16 == 0:
                print(flush=True)
                self.row_started = False

    def result(self, address: int) -> None:
        self._write_until(address + 1)
        self._start_row()

    def finish(self) -> None:
        self._write_until(0x80)
        if not self.scan.complete:
            print(
                "ohbp: scan incomplete; ?? marks addresses without a confirmed result",
                file=sys.stderr,
            )


def _confirm_i2c(args: argparse.Namespace) -> bool:
    if getattr(args, "yes"):
        return True
    if getattr(args, "family") == "i2cdetect":
        mode_warning = (
            " Read-direction probes can leave a target holding SDA low."
            if getattr(args, "probe_mode") == "read"
            else ""
        )
        warning = (
            "WARNING: scanning sends one address probe to each selected I2C "
            "address; targets may react, and ACK does not identify a device."
            + mode_warning
        )
    else:
        warning = "WARNING: this I2C operation may alter the selected device."
    if args.reset_usb_on_start:
        warning += " USB reset interrupts every adapter interface."
    warning += " Continue? [y/N] "
    print(warning, end="", file=sys.stderr, flush=True)
    if sys.stdin.readline().strip().lower() in ("y", "yes"):
        return True
    print("Aborted.", file=sys.stderr)
    return False


def _open_bus_adapter(args: argparse.Namespace) -> HidAdapter:
    if args.reset_usb_on_start:
        return open_adapter(args.device, reset_usb_on_start=True)
    return open_adapter(args.device, unverified_bus_io=True)


def _validate_spi_options(args: argparse.Namespace) -> None:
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
    if not 0 <= args.spi_cs_polarity_mask <= 0xFF:
        raise ValueError("SPI chip-select polarity mask must be between 0 and 0xff")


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
    bus_commands = ("i2cget", "i2cset", "i2ctransfer", "i2cdetect", "spidev_test")
    if args.family in bus_commands and not 0 <= args.channel <= 15:
        print("ohbp: channel must be between 0 and 15", file=sys.stderr)
        return 2
    scan: _ScanState | None = None
    scan_output: _ScanOutput | None = None

    try:
        if args.family == "device":
            if args.device_command == "list":
                selectors = discover_adapters()
                if selectors:
                    print("OHBP HID interface candidates:")
                    for selector in selectors:
                        print(f"  {selector}")
                else:
                    print("No OHBP HID interface candidates found.")
            else:
                with open_adapter(args.device) as adapter:
                    _print_device_info(adapter)
        elif args.family == "i2cdetect":
            if not 0x08 <= args.start_address <= 0x77:
                raise ValueError("start address must be between 0x08 and 0x77")
            if not 0x08 <= args.end_address <= 0x77:
                raise ValueError("end address must be between 0x08 and 0x77")
            if args.start_address > args.end_address:
                raise ValueError("start address must not exceed end address")
            if not args.yes and not _confirm_i2c(args):
                return 1
            if args.reset_usb_on_start:
                print("ohbp: opening adapter and resetting USB...", file=sys.stderr, flush=True)
            with _open_bus_adapter(args) as adapter:
                i2c_channel = open_i2c_channel(adapter, args.channel)
                with SMBus(i2c_channel) as bus:
                    supported = (
                        i2c_channel.capabilities.probe
                        if args.probe_mode == "write"
                        else i2c_channel.capabilities.read_direction_probe
                    )
                    if not supported:
                        raise UnsupportedOperationError(
                            f"adapter does not advertise {args.probe_mode}-direction "
                            "address probes; inspect capabilities with `ohbp device info`"
                        )
                    scan = _ScanState(
                        args.start_address, args.end_address, args.probe_mode
                    )
                    scan_output = _ScanOutput(scan)
                    _scan_addresses(bus, scan, scan_output.result)
                    scan.complete = True
            scan_output.finish()
            scan_output = None
        elif args.family in ("i2cget", "i2cset", "i2ctransfer"):
            request = _prepare(args)
            if not args.yes and not _confirm_i2c(args):
                return 1
            with _open_bus_adapter(args) as adapter:
                with SMBus(open_i2c_channel(adapter, args.channel)) as bus:
                    output = _execute(request, bus)
                    if output is not None:
                        print(output)
        else:
            _validate_spi_options(args)
            with _open_bus_adapter(args) as adapter:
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
        if scan_output is not None:
            scan_output.finish()
        _report_error(f"completion unknown: {exc}", exc)
        return 1
    except DeviceError as exc:
        if scan_output is not None:
            scan_output.finish()
        status_name = _DEVICE_STATUS_NAMES.get(exc.status)
        status_detail = f" ({status_name})" if status_name else ""
        _report_error(
            f"device error: {exc}{status_detail} (write count {exc.write_count}, "
            f"read count {len(exc.read_data)})",
            exc,
        )
        return 1
    except TransportError as exc:
        if scan_output is not None:
            scan_output.finish()
        _report_error(f"transport error: {exc}", exc)
        return 1
    except (OpenHidBusError, ValueError, OSError) as exc:
        if scan_output is not None:
            scan_output.finish()
        _report_error(str(exc), exc)
        return 1
    return 0
