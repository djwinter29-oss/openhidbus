# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Command-line frontend; all bus operations use the host library."""

import argparse
import json
import sys
from collections.abc import Sequence

from openhidbus.adapter import HidAdapter, discover_adapters, open_adapter
from openhidbus.cli.arguments import _parser
from openhidbus.cli.configuration import _apply_settings, _validate_settings_adapter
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
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
    _cleanup_preserving_error,
)
from openhidbus.i2c import (
    I2cInfo,
    I2cTransferResult,
    SMBus,
    open_i2c_channel,
    read_i2c_info,
)
from openhidbus.i2c.channel import I2cClockResult
from openhidbus.session.reset import SystemResetAuthorization
from openhidbus.spi import (
    SpiDev,
    SpiInfo,
    SpiTransferResult,
    open_spi_channel,
    read_spi_info,
)
from openhidbus.spi.channel import SpiChannel, SpiClockResult, SpiConfigResult

_DEVICE_STATUS_NAMES = {
    0x00: "OK",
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


def _control_response(result: object) -> tuple[int, int | None] | None:
    if isinstance(result, int) and not isinstance(result, bool) and 0 <= result <= 0xFF:
        return result, None
    if (
        isinstance(result, tuple) and len(result) == 2
        and isinstance(result[0], int) and not isinstance(result[0], bool)
        and 0 <= result[0] <= 0xFF
        and (
            (result[0] == 0 and isinstance(result[1], int) and not isinstance(result[1], bool))
            or (result[0] != 0 and result[1] is None)
        )
    ):
        return result[0], result[1]
    return None


def _control_response_text(result: tuple[int, int | None]) -> str:
    status, rate = result
    name = _DEVICE_STATUS_NAMES.get(status)
    detail = f" ({name})" if name else ""
    clock = f", accepted clock {rate} Hz" if rate is not None else ""
    return f"status 0x{status:02x}{detail}{clock}"


def _report_error(message: str, exc: BaseException) -> None:
    print(f"ohbp: {message}", file=sys.stderr)
    control = _control_response(getattr(exc, "control_result", None))
    if control is not None:
        print(
            f"ohbp: control response: {_control_response_text(control)}; "
            "INFO confirmation incomplete",
            file=sys.stderr,
        )
    clock = getattr(exc, "confirmed_clock_result", None)
    if isinstance(clock, (I2cClockResult, SpiClockResult)):
        bus = "I2C" if isinstance(clock, I2cClockResult) else "SPI"
        print(
            f"ohbp: earlier {bus} clock response accepted {clock.accepted_rate_hz} Hz "
            "and INFO confirmed it",
            file=sys.stderr,
        )
    configuration = getattr(exc, "spi_configuration_result", None)
    if isinstance(configuration, SpiConfigResult):
        print(
            "ohbp: earlier SPI configuration response was accepted and INFO confirmed",
            file=sys.stderr,
        )
    if getattr(exc, "bus_operation_not_submitted", False):
        print("ohbp: requested bus operation was not submitted", file=sys.stderr)
    write_error = getattr(exc, "write_error", None)
    if isinstance(write_error, Exception):
        print(f"ohbp: Output submission failed ({type(write_error).__name__})", file=sys.stderr)
    completion_error = getattr(exc, "completion_error", None)
    if isinstance(completion_error, Exception):
        print(
            f"ohbp: response reconciliation failed ({type(completion_error).__name__})",
            file=sys.stderr,
        )
    info = getattr(exc, "channel_info", None)
    if isinstance(info, (I2cInfo, SpiInfo)):
        states = {0: "ready", 1: "inhibited", 2: "resetting", 3: "clock not set"}
        print(f"ohbp: channel state: {states.get(info.state, 'invalid')}", file=sys.stderr)
    elif info is not None:
        print("ohbp: status check returned an invalid snapshot", file=sys.stderr)
    for error in getattr(exc, "cleanup_errors", ()):
        action = "status check" if getattr(error, "_ohbp_status_check_failure", False) else "cleanup"
        print(f"ohbp: {action} failed ({type(error).__name__})", file=sys.stderr)
    result = getattr(exc, "request_result", None)
    retained_control = _control_response(result)
    status = (
        exc.status if isinstance(exc, DeviceError)
        else result.status if isinstance(result, (I2cTransferResult, SpiTransferResult))
        else retained_control[0] if retained_control is not None
        else None
    )
    if (isinstance(info, (I2cInfo, SpiInfo)) and info.state == 1) or status in (0x0A, 0x15):
        print(
            "ohbp: stop using the channel. After assessing hardware safety and "
            "outstanding traffic, recover with `ohbp device reset` or reconnect "
            "the adapter.",
            file=sys.stderr,
        )
    elif isinstance(info, (I2cInfo, SpiInfo)) and info.state == 2:
        print(
            "ohbp: the channel is resetting; wait and check its status before deciding "
            "how to proceed.",
            file=sys.stderr,
        )
    elif isinstance(exc, SessionMismatchError) or status == 0x0B:
        print(
            "ohbp: the session may have changed; rediscover the adapter and assess any "
            "previous operation before continuing.",
            file=sys.stderr,
        )
    elif status == 0x09:
        print(
            "ohbp: shared hardware is busy; check other activity before requesting "
            "another operation.",
            file=sys.stderr,
        )
    elif status in (0x07, 0x13, 0x14):
        print(
            "ohbp: inspect the bus and attached devices; assess whether another "
            "operation is safe.",
            file=sys.stderr,
        )
    elif isinstance(exc, CompletionUnknownError):
        if getattr(exc, "bus_operation_not_submitted", False):
            print(
                "ohbp: assess preparation and earlier work before requesting another operation.",
                file=sys.stderr,
            )
        else:
            print(
                "ohbp: the operation may have executed; assess its effects before "
                "requesting another operation.",
                file=sys.stderr,
            )
    elif status == 0x08:
        print(
            "ohbp: an earlier operation may have executed; check its outcome before "
            "requesting another operation.",
            file=sys.stderr,
        )
    elif status is not None and status != 0:
        print(
            "ohbp: check the device status and bus documentation before deciding "
            "whether another operation is safe.",
            file=sys.stderr,
        )
    elif isinstance(exc, TransportError):
        print(
            "ohbp: check the connection and adapter state, and assess any prior "
            "operation before continuing.",
            file=sys.stderr,
        )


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
    warning += " Continue? [y/N] "
    print(warning, end="", file=sys.stderr, flush=True)
    if sys.stdin.readline().strip().lower() in ("y", "yes"):
        return True
    print("Aborted.", file=sys.stderr)
    return False


def _open_bus_adapter(args: argparse.Namespace) -> HidAdapter:
    return open_adapter(args.device, unverified_bus_io=True)


def _i2c_rate(adapter: HidAdapter, args: argparse.Namespace) -> int | None:
    if args.i2c_rate_hz is not None:
        return int(args.i2c_rate_hz)
    read_i2c_info(adapter, args.channel)
    return None


def _spi_rate(adapter: HidAdapter, args: argparse.Namespace) -> int | None:
    if args.max_speed is not None:
        return int(args.max_speed)
    read_spi_info(adapter, args.channel)
    return None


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
    if args.spi_cs_polarity_mask is None:
        raise ValueError("SPI requires --spi-cs-polarity-mask")
    if not 0 <= args.spi_cs_polarity_mask <= 0xFF:
        raise ValueError("SPI chip-select polarity mask must be between 0 and 0xff")
    if args.channel not in args.no_external_selects:
        raise ValueError("SPI requires --no-external-selects for the selected channel")


def _print_device_info(adapter: HidAdapter) -> None:
    identity = adapter.identity
    version = identity.firmware_version
    print(f"adapter: {json.dumps(adapter.selector)}")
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


def _confirm_system_reset(args: argparse.Namespace) -> bool:
    if args.yes:
        return True
    print(
        "WARNING: System Reset reboots the adapter and interrupts every I2C and SPI "
        "channel; attached devices may observe aborted transfers and released "
        "selects. Continue only if no other program uses the adapter, no earlier "
        "reset can still arrive, and a board-wide reset is safe. Continue? [y/N] ",
        end="",
        file=sys.stderr,
        flush=True,
    )
    if sys.stdin.readline().strip().lower() in ("y", "yes"):
        return True
    print("Aborted.", file=sys.stderr)
    return False


def _system_reset(args: argparse.Namespace) -> int:
    if not _confirm_system_reset(args):
        return 1
    with open_adapter(args.device) as adapter:
        outcome = adapter.request_system_reset(SystemResetAuthorization(True, True))
        if outcome.accepted is not True:
            error = outcome.error
            detail = f" ({type(error).__name__})" if error is not None else ""
            print(
                f"ohbp: System Reset write did not complete{detail}; the adapter may "
                "still reboot. Do not repeat the reset: wait, then check with "
                "`ohbp device info`, or reconnect the adapter.",
                file=sys.stderr,
            )
            return 1
        try:
            returned = adapter.wait_for_system_reset(outcome, timeout=args.timeout)
        except (OpenHidBusError, OSError) as exc:
            cause = f" ({exc.__cause__})" if exc.__cause__ is not None else ""
            print(
                f"ohbp: System Reset was accepted but the restart was not confirmed: "
                f"{exc}{cause}. Do not repeat the reset: check `ohbp device list`, or "
                "reconnect the adapter.",
                file=sys.stderr,
            )
            return 1
    with returned:
        print("System Reset complete; adapter is ready.")
        print(f"adapter: {json.dumps(returned.selector)}")
        print(f"session_id: {returned.identity.session_id}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    bus_commands = ("i2cget", "i2cset", "i2ctransfer", "i2cdetect", "spidev_test")
    settings = None
    if args.family in bus_commands:
        try:
            settings = _apply_settings(args)
        except (ValueError, OSError) as exc:
            print(f"ohbp: configuration error: {exc}", file=sys.stderr)
            return 1
    if args.family in bus_commands and not 0 <= args.channel <= 15:
        print("ohbp: channel must be between 0 and 15", file=sys.stderr)
        return 2
    if args.family in ("i2cget", "i2cset", "i2ctransfer", "i2cdetect"):
        if args.i2c_rate_hz is not None and not 1 <= args.i2c_rate_hz <= 1_000_000:
            print("ohbp: I2C rate must be between 1 Hz and 1 MHz", file=sys.stderr)
            return 2
    scan: _ScanState | None = None
    scan_output: _ScanOutput | None = None
    requested_read = 0

    try:
        if args.family == "device":
            if args.device_command == "list":
                selectors = discover_adapters()
                if selectors:
                    print("OHBP HID interface candidates:")
                    for selector in selectors:
                        print(f"  {json.dumps(selector)}")
                else:
                    print("No OHBP HID interface candidates found.")
            elif args.device_command == "reset":
                return _system_reset(args)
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
            with _open_bus_adapter(args) as adapter:
                _validate_settings_adapter(settings, adapter, args.no_external_selects)
                i2c_channel = open_i2c_channel(
                    adapter, args.channel, rate_hz=_i2c_rate(adapter, args)
                )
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
            if request.command == "get":
                requested_read = (
                    request.length if request.mode == "i" else 2 if request.mode == "w" else 1
                )
            elif request.command == "transfer" and request.mode.endswith("r"):
                requested_read = len(bytes(request.messages[-1]))
            if not args.yes and not _confirm_i2c(args):
                return 1
            with _open_bus_adapter(args) as adapter:
                _validate_settings_adapter(settings, adapter, args.no_external_selects)
                with SMBus(
                    open_i2c_channel(adapter, args.channel, rate_hz=_i2c_rate(adapter, args))
                ) as bus:
                    output = _execute(request, bus)
                    if output is not None:
                        print(output)
        else:
            _validate_spi_options(args)
            requested_read = len(args.tx)
            with _open_bus_adapter(args) as adapter:
                _validate_settings_adapter(settings, adapter, args.no_external_selects)
                speed = _spi_rate(adapter, args)
                channel: SpiChannel = open_spi_channel(
                    adapter, args.channel, args.spi_cs_polarity_mask,
                    no_external_selects=True,
                )
                try:
                    spi = SpiDev(channel, args.cs)
                except ValueError as exc:
                    _cleanup_preserving_error(channel.close, exc)
                    raise
                with spi:
                    spi.mode = args.mode
                    if speed is not None:
                        spi.max_speed_hz = speed
                    spi.lsbfirst = args.lsb_first
                    spi.cshigh = args.cs_high
                    received = spi.xfer2(args.tx)
                    if args.verbose:
                        print(f"TX | {args.tx.hex(' ').upper()}")
                        print(f"RX | {bytes(received).hex(' ').upper()}")
                    else:
                        print(bytes(received).hex())
                    print(f"clock_hz: {spi.committed_speed_hz}", file=sys.stderr)
    except KeyboardInterrupt as exc:
        if scan_output is not None:
            scan_output.finish()
        result = getattr(exc, "request_result", None)
        if isinstance(result, (I2cTransferResult, SpiTransferResult)):
            if result.read_data and requested_read and len(result.read_data) <= requested_read:
                print(" ".join(f"0x{value:02x}" for value in result.read_data))
                detail = "partial " if len(result.read_data) < requested_read else ""
                print(f"ohbp: {detail}read data from interrupted operation", file=sys.stderr)
            write_count = "unknown" if result.write_count == 0xFFFF else str(result.write_count)
            message = (
                f"interrupted; request returned status 0x{result.status:02x} "
                f"(write count {write_count}, read count {len(result.read_data)})"
            )
        elif (control := _control_response(result)) is not None:
            message = f"interrupted; control response: {_control_response_text(control)}"
            if control[0] == 0:
                message += "; INFO confirmation is required"
        elif result is not None:
            message = "interrupted; an unrecognized response was retained"
        elif _control_response(getattr(exc, "control_result", None)) is not None:
            message = "interrupted during control INFO confirmation"
        elif getattr(exc, "request_not_submitted", False):
            message = "interrupted; request was not submitted"
        elif getattr(exc, "bus_operation_not_submitted", False):
            message = "interrupted during bus preparation; control completion may be unknown"
        else:
            message = "interrupted; submitted work may have executed and its completion may be unknown"
        _report_error(message, exc)
        return 130
    except CompletionUnknownError as exc:
        if scan_output is not None:
            scan_output.finish()
        _report_error(f"completion unknown: {exc}", exc)
        return 1
    except DeviceError as exc:
        if scan_output is not None:
            scan_output.finish()
        if exc.read_data and requested_read and len(exc.read_data) <= requested_read:
            print(" ".join(f"0x{value:02x}" for value in exc.read_data))
            detail = "partial " if len(exc.read_data) < requested_read else ""
            print(f"ohbp: {detail}read data from failed operation", file=sys.stderr)
        status_name = _DEVICE_STATUS_NAMES.get(exc.status)
        status_detail = f" ({status_name})" if status_name else ""
        write_count = "unknown" if exc.write_count == 0xFFFF else str(exc.write_count)
        _report_error(
            f"device error: {exc}{status_detail} (write count {write_count}, "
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
