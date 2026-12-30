# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Command-line frontend; all bus operations use the host library."""

import argparse
import errno
import json
import os
import sys
from collections.abc import Callable, Sequence
from concurrent.futures import Future
from dataclasses import dataclass
from threading import Thread
from time import monotonic
from typing import Any, TextIO, TypeVar, cast

from openhidbus import SystemResetAuthorization
from openhidbus.adapter import HidAdapter, discover_adapters, open_adapter
from openhidbus.cli.arguments import _parser
from openhidbus.cli.configuration import (
    _apply_settings,
    _Settings,
    _validate_settings_adapter,
)
from openhidbus.cli.i2c_tools import (
    _execute,
    _prepare,
    _scan_addresses,
    _ScanState,
)
from openhidbus.cli.reporting import (
    _DEVICE_STATUS_NAMES,
    _channel_state_name,
    _control_response,
    _control_response_text,
    _report_error,
)
from openhidbus.errors import (
    CompletionUnknownError,
    DeviceError,
    NotFoundError,
    OpenHidBusError,
    TransportError,
    UnsupportedOperationError,
    _cleanup_preserving_error,
    _evidence,
)
from openhidbus.i2c import (
    I2cTransferResult,
    SMBus,
    open_i2c_channel,
    read_i2c_info,
)
from openhidbus.session.reset import SystemResetOutcome
from openhidbus.spi import (
    SpiDev,
    SpiTransferResult,
    open_spi_channel,
    read_spi_info,
)
from openhidbus.spi.channel import SpiChannel

_BUS_COMMANDS = ("i2cget", "i2cset", "i2ctransfer", "i2cdetect", "spidev_test")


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


def _confirm(args: argparse.Namespace, warning: str) -> bool:
    if args.yes:
        return True
    print(warning + " Continue? [y/N] ", end="", file=sys.stderr, flush=True)
    if sys.stdin.readline().strip().lower() in ("y", "yes"):
        return True
    print("Aborted.", file=sys.stderr)
    return False


def _confirm_i2c(args: argparse.Namespace) -> bool:
    if args.family == "i2cdetect":
        mode_warning = (
            " Read-direction probes can leave a target holding SDA low."
            if args.probe_mode == "read"
            else ""
        )
        warning = (
            "WARNING: scanning sends one address probe to each selected I2C "
            "address; targets may react, and ACK does not identify a device." + mode_warning
        )
    else:
        warning = "WARNING: this I2C operation may alter the selected device."
    return _confirm(args, warning)


def _confirm_spi(args: argparse.Namespace) -> bool:
    return _confirm(
        args,
        "WARNING: this SPI exchange asserts the selected chip select and sends "
        "the given bytes; it may alter the selected device.",
    )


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
        raise ValueError(
            "SPI requires --spi-cs-polarity-mask matching the board's chip-select wiring; "
            "'ohbp device info' shows the adapter's current cs_polarity_mask"
        )
    if not 0 <= args.spi_cs_polarity_mask <= 0xFF:
        raise ValueError("SPI chip-select polarity mask must be between 0 and 0xff")
    if args.channel not in args.no_external_selects:
        raise ValueError("SPI requires --no-external-selects for the selected channel")


def _print_device_info(adapter: HidAdapter) -> None:
    identity = adapter.identity
    version = identity.firmware_version
    print(f"adapter: {json.dumps(adapter.selector)}")
    print(f"board: {identity.board_name or 'not reported'}")
    print(f"mcu: {identity.mcu_name or 'not reported'}")
    print(f"firmware: {'.'.join(map(str, version)) if version else 'not reported'}")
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
        print(f"  state: {_channel_state_name(info.state)}; clock_hz: {info.clock_hz}; topology: 1")
        print(
            f"  max_write: {caps.max_write}; max_read: {caps.max_read}; "
            f"max_message_size: {caps.max_message_size}"
        )
        print(
            f"  write_read: {caps.write_read}; ten_bit: {info.ten_bit}; "
            f"probe: {caps.probe}; count_prefixed_read: {caps.count_prefixed_read}; "
            f"read_direction_probe: {caps.read_direction_probe}"
        )
        print(f"  stretch_ms: {info.stretch_ms}; operation_ms: {info.operation_ms}")
    for channel, (info_id, data_id) in enumerate(identity.spi_report_ids()):
        try:
            spi_info = adapter.spi_info(channel)
        except ValueError:
            print(f"SPI {channel}: unavailable (invalid INFO)")
            continue
        spi_caps = spi_info.capabilities
        print(f"SPI {channel}: INFO 0x{info_id:02x}, data 0x{data_id:02x}")
        print(
            f"  state: {_channel_state_name(spi_info.state)}; clock_hz: {spi_info.clock_hz}; "
            f"min_hz: {spi_caps.min_hz}; max_hz: {spi_caps.max_hz}"
        )
        print(
            f"  max_write: {spi_caps.max_write}; max_read: {spi_caps.max_read}; "
            f"max_exchange: {spi_caps.max_exchange}; "
            f"max_message_size: {spi_caps.max_message_size}"
        )
        print(
            f"  modes_mask: 0x{spi_caps.modes:x}; lsb_first: {spi_caps.lsb_first}; "
            f"cs_count: {spi_caps.cs_count}; cs_polarity_mask: 0x{spi_caps.cs_high:02x}"
        )
        print(
            f"  settings: 0x{spi_info.settings:02x}; "
            f"config_features: 0x{spi_info.config_features:02x}; "
            f"word_delay_us: {spi_info.word_delay_us}; "
            f"post_transfer_delay_us: {spi_info.post_transfer_delay_us}; "
            f"operation_ms: {spi_info.operation_ms}"
        )


def _confirm_system_reset(args: argparse.Namespace) -> bool:
    return _confirm(
        args,
        "WARNING: System Reset reboots the adapter and interrupts every I2C and SPI "
        "channel; attached devices may observe aborted transfers and released "
        "selects. Continue only if no other program uses the adapter, no earlier "
        "reset can still arrive, and a board-wide reset is safe.",
    )


def _start_reset_recovery(
    adapter: HidAdapter, outcome: SystemResetOutcome, timeout: float
) -> Future[HidAdapter]:
    result: Future[HidAdapter] = Future()

    def recover() -> None:
        try:
            result.set_result(adapter.wait_for_system_reset(outcome, timeout=timeout))
        except BaseException as exc:
            result.set_exception(exc)

    Thread(target=recover, name="openhidbus-reset-recovery", daemon=False).start()
    return result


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
                "still reboot. Automatic recovery cannot confirm it; manual intervention "
                "is required. Do not repeat the reset; check the adapter or reconnect it "
                "when safe for the board. Cleanup may still be pending.",
                file=sys.stderr,
                flush=True,
            )
            return 1
        deadline = monotonic() + args.timeout
        recovery = _start_reset_recovery(adapter, outcome, args.timeout)
        try:
            returned = recovery.result(timeout=max(0.0, deadline - monotonic()))
            if monotonic() >= deadline:
                raise TimeoutError("System Reset return deadline expired")
        except (OpenHidBusError, OSError) as exc:
            cause = f" ({exc.__cause__})" if exc.__cause__ is not None else ""
            detail = str(exc) or "return deadline expired"
            print(
                f"ohbp: System Reset was accepted but the restart was not confirmed: "
                f"{detail}{cause}. Automatic recovery could not confirm restart; manual "
                "intervention is required. Do not repeat the reset; check the adapter "
                "or reconnect it when safe for the board. Cleanup may still be pending.",
                file=sys.stderr,
                flush=True,
            )
            if isinstance(exc, TimeoutError):
                try:
                    late = recovery.result()
                except (OpenHidBusError, OSError) as late_error:
                    if late_error is not exc:
                        late_cause = (
                            f" ({late_error.__cause__})"
                            if late_error.__cause__ is not None
                            else ""
                        )
                        print(
                            f"ohbp: late reset recovery or cleanup ended: "
                            f"{late_error}{late_cause}",
                            file=sys.stderr,
                            flush=True,
                        )
                else:
                    late.close()
            return 1
    with returned:
        print("System Reset complete; adapter is ready.")
        print(f"adapter: {json.dumps(returned.selector)}")
        print(f"session_id: {returned.identity.session_id}")
    return 0


@dataclass
class _RunState:
    """Output state needed to report a failure after partial progress."""

    scan_output: _ScanOutput | None = None
    requested_read: int = 0

    def finish_scan(self) -> None:
        if self.scan_output is not None:
            self.scan_output.finish()
            self.scan_output = None


def _run_device(args: argparse.Namespace) -> int:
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
    return 0


def _run_i2cdetect(args: argparse.Namespace, settings: _Settings | None, state: _RunState) -> int:
    if not 0x08 <= args.start_address <= 0x77:
        raise ValueError("start address must be between 0x08 and 0x77")
    if not 0x08 <= args.end_address <= 0x77:
        raise ValueError("end address must be between 0x08 and 0x77")
    if args.start_address > args.end_address:
        raise ValueError("start address must not exceed end address")
    if not _confirm_i2c(args):
        return 1
    with _open_bus_adapter(args) as adapter:
        _validate_settings_adapter(settings, adapter, args.no_external_selects)
        i2c_channel = open_i2c_channel(adapter, args.channel, rate_hz=_i2c_rate(adapter, args))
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
            scan = _ScanState(args.start_address, args.end_address, args.probe_mode)
            state.scan_output = _ScanOutput(scan)
            _scan_addresses(bus, scan, state.scan_output.result)
            scan.complete = True
    state.finish_scan()
    return 0


def _run_i2c(args: argparse.Namespace, settings: _Settings | None, state: _RunState) -> int:
    request = _prepare(args)
    if request.command == "get":
        state.requested_read = (
            request.length if request.mode == "i" else 2 if request.mode == "w" else 1
        )
    elif request.command == "transfer" and request.mode.endswith("r"):
        state.requested_read = len(request.messages[-1])
    if not _confirm_i2c(args):
        return 1
    with _open_bus_adapter(args) as adapter:
        _validate_settings_adapter(settings, adapter, args.no_external_selects)
        with SMBus(
            open_i2c_channel(adapter, args.channel, rate_hz=_i2c_rate(adapter, args))
        ) as bus:
            output = _execute(request, bus)
            if output is not None:
                print(output)
    return 0


def _run_spi(args: argparse.Namespace, settings: _Settings | None, state: _RunState) -> int:
    _validate_spi_options(args)
    state.requested_read = len(args.tx)
    if not _confirm_spi(args):
        return 1
    with _open_bus_adapter(args) as adapter:
        _validate_settings_adapter(settings, adapter, args.no_external_selects)
        speed = _spi_rate(adapter, args)
        channel: SpiChannel = open_spi_channel(
            adapter,
            args.channel,
            args.spi_cs_polarity_mask,
            no_external_selects=True,
        )
        try:
            spi = SpiDev(channel, args.cs)
        except (ValueError, NotFoundError) as exc:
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
    return 0


def _print_partial_read(data: bytes, requested_read: int, operation: str) -> None:
    if data and requested_read and len(data) <= requested_read:
        print(" ".join(f"0x{value:02x}" for value in data))
        detail = "partial " if len(data) < requested_read else ""
        print(f"ohbp: {detail}read data from {operation}", file=sys.stderr)


def _interruption_message(exc: KeyboardInterrupt, requested_read: int) -> str:
    result = _evidence(exc, "request_result")
    if isinstance(result, (I2cTransferResult, SpiTransferResult)):
        _print_partial_read(result.read_data, requested_read, "interrupted operation")
        write_count = "unknown" if result.write_count == 0xFFFF else str(result.write_count)
        return (
            f"interrupted; request returned status 0x{result.status:02x} "
            f"(write count {write_count}, read count {len(result.read_data)})"
        )
    if (control := _control_response(result)) is not None:
        message = f"interrupted; control response: {_control_response_text(control)}"
        if control[0] == 0:
            message += "; INFO confirmation is required"
        return message
    if result is not None:
        return "interrupted; an unrecognized response was retained"
    if _control_response(_evidence(exc, "control_result")) is not None:
        return "interrupted during control INFO confirmation"
    if _evidence(exc, "request_not_submitted"):
        return "interrupted; request was not submitted"
    if _evidence(exc, "bus_operation_not_submitted"):
        return "interrupted during bus preparation; control completion may be unknown"
    return "interrupted; submitted work may have executed and its completion may be unknown"


def _validate_bus_arguments(args: argparse.Namespace) -> str | None:
    if not 0 <= args.channel <= 15:
        return "channel must be between 0 and 15"
    if (
        args.family != "spidev_test"
        and args.i2c_rate_hz is not None
        and not 1 <= args.i2c_rate_hz <= 1_000_000
    ):
        return "I2C rate must be between 1 Hz and 1 MHz"
    return None


_T = TypeVar("_T")


class _OutputError(OSError):
    """Standard output could not be written."""


def _output_call(call: Callable[[], _T]) -> _T:
    try:
        return call()
    except BrokenPipeError:
        raise
    except OSError as exc:
        # Windows reports a write to a closed pipe as EINVAL rather than EPIPE.
        if sys.platform == "win32" and exc.errno == errno.EINVAL:
            raise BrokenPipeError(errno.EPIPE, "output reader closed") from exc
        raise _OutputError(exc.errno, exc.strerror) from exc


class _Output:
    """Standard output that reports a departed reader as BrokenPipeError."""

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream

    def write(self, text: str) -> int:
        return _output_call(lambda: self._stream.write(text))

    def flush(self) -> None:
        _output_call(self._stream.flush)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


def main(argv: Sequence[str] | None = None) -> int:
    stdout = sys.stdout
    sys.stdout = cast(TextIO, _Output(stdout))
    try:
        status = _main(argv)
        sys.stdout.flush()
    except BrokenPipeError:
        _discard_output(stdout)
        return 1
    except _OutputError as exc:
        print(f"ohbp: cannot write output: {exc}", file=sys.stderr)
        _discard_output(stdout)
        return 1
    finally:
        sys.stdout = stdout
    return status


def _discard_output(stdout: TextIO) -> None:
    # The reader closed standard output; stop writing and avoid a second failure at exit.
    try:
        descriptor = stdout.fileno()
    except (AttributeError, OSError, ValueError):
        return
    devnull = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull, descriptor)
    finally:
        os.close(devnull)


def _run_command(args: argparse.Namespace, settings: _Settings | None, state: _RunState) -> int:
    if args.family == "device":
        return _run_device(args)
    if args.family == "i2cdetect":
        return _run_i2cdetect(args, settings, state)
    if args.family in ("i2cget", "i2cset", "i2ctransfer"):
        return _run_i2c(args, settings, state)
    return _run_spi(args, settings, state)


def _main(argv: Sequence[str] | None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    settings = None
    if args.family in _BUS_COMMANDS:
        try:
            settings = _apply_settings(args)
        except (ValueError, OSError) as exc:
            print(f"ohbp: configuration error: {exc}", file=sys.stderr)
            return 1
        if (problem := _validate_bus_arguments(args)) is not None:
            print(f"ohbp: {problem}", file=sys.stderr)
            return 2
    state = _RunState()
    try:
        return _run_command(args, settings, state)
    except (BrokenPipeError, _OutputError):
        raise
    except KeyboardInterrupt as exc:
        state.finish_scan()
        _report_error(_interruption_message(exc, state.requested_read), exc)
        return 130
    except CompletionUnknownError as exc:
        state.finish_scan()
        _report_error(f"completion unknown: {exc}", exc)
        return 1
    except DeviceError as exc:
        state.finish_scan()
        _print_partial_read(exc.read_data, state.requested_read, "failed operation")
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
        state.finish_scan()
        _report_error(f"transport error: {exc}", exc)
        return 1
    except (OpenHidBusError, ValueError, OSError) as exc:
        state.finish_scan()
        _report_error(str(exc), exc)
        return 1
