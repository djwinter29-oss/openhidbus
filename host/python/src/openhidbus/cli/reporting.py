# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Command-line error, evidence and recovery-guidance reporting."""

import sys

from openhidbus import HidDiscoveryTimeout
from openhidbus.errors import (
    CompletionUnknownError,
    DeviceError,
    NotFoundError,
    SessionMismatchError,
    TransportError,
    _evidence,
)
from openhidbus.ohbp.i2c_channel import I2cClockResult
from openhidbus.ohbp.i2c_commands import I2cTransferResult
from openhidbus.ohbp.i2c_info import I2cInfo
from openhidbus.ohbp.spi_channel import SpiClockResult, SpiConfigResult
from openhidbus.ohbp.spi_commands import SpiTransferResult
from openhidbus.ohbp.spi_info import SpiInfo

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


_CHANNEL_STATES = {0: "ready", 1: "inhibited", 2: "resetting", 3: "clock not set"}


def _channel_state_name(state: int) -> str:
    return _CHANNEL_STATES.get(state, f"invalid ({state})")


def _control_response(result: object) -> tuple[int, int | None] | None:
    if isinstance(result, int) and not isinstance(result, bool) and 0 <= result <= 0xFF:
        return result, None
    if (
        isinstance(result, tuple)
        and len(result) == 2
        and isinstance(result[0], int)
        and not isinstance(result[0], bool)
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
    _report_evidence(exc)
    guidance = _recovery_guidance(exc)
    if guidance is not None:
        print(f"ohbp: {guidance}", file=sys.stderr)


def _report_evidence(exc: BaseException) -> None:
    lines: list[str] = []
    control = _control_response(_evidence(exc, "control_result"))
    if control is not None:
        lines.append(
            f"control response: {_control_response_text(control)}; INFO confirmation incomplete"
        )
    clock = _evidence(exc, "confirmed_clock_result")
    if isinstance(clock, (I2cClockResult, SpiClockResult)):
        bus = "I2C" if isinstance(clock, I2cClockResult) else "SPI"
        lines.append(
            f"earlier {bus} clock response accepted {clock.accepted_rate_hz} Hz "
            "and INFO confirmed it"
        )
    if isinstance(_evidence(exc, "spi_configuration_result"), SpiConfigResult):
        lines.append("earlier SPI configuration response was accepted and INFO confirmed")
    if _evidence(exc, "bus_operation_not_submitted"):
        lines.append("requested bus operation was not submitted")
    write_error = _evidence(exc, "write_error")
    if isinstance(write_error, Exception):
        lines.append(f"Output submission failed ({type(write_error).__name__})")
    completion_error = _evidence(exc, "completion_error")
    if isinstance(completion_error, Exception):
        lines.append(f"response reconciliation failed ({type(completion_error).__name__})")
    info = _evidence(exc, "channel_info")
    if isinstance(info, (I2cInfo, SpiInfo)):
        lines.append(f"channel state: {_CHANNEL_STATES.get(info.state, 'invalid')}")
    elif info is not None:
        lines.append("status check returned an invalid snapshot")
    for error in _evidence(exc, "cleanup_errors"):
        action = "status check" if _evidence(error, "_ohbp_status_check_failure") else "cleanup"
        lines.append(f"{action} failed ({type(error).__name__})")
    for line in lines:
        print(f"ohbp: {line}", file=sys.stderr)


def _reported_status(exc: BaseException) -> int | None:
    if isinstance(exc, DeviceError):
        return exc.status
    result = _evidence(exc, "request_result")
    if isinstance(result, (I2cTransferResult, SpiTransferResult)):
        return result.status
    retained_control = _control_response(result)
    return retained_control[0] if retained_control is not None else None


_STATUS_GUIDANCE = {
    0x08: (
        "an earlier operation may have executed; check its outcome before "
        "requesting another operation."
    ),
    0x10: "no device acknowledged the address; check the address, wiring and target power.",
    0x11: (
        "the target rejected a data byte; check the register and data against "
        "the device documentation."
    ),
}


def _open_guidance(exc: BaseException) -> str | None:
    """Return guidance for a failure while opening the adapter, before any bus I/O."""
    if isinstance(exc, HidDiscoveryTimeout):
        return (
            "no bus operation was attempted; wait for pending cleanup before reopening the adapter."
        )
    if _evidence(exc, "_ohbp_invalid_adapter_report"):
        return (
            "no bus operation was attempted; the adapter's reports do not follow "
            "the protocol, so check or update its firmware."
        )
    if _evidence(exc, "_ohbp_discovery_failure") and isinstance(exc, NotFoundError):
        return (
            "check that the adapter is connected and accessible; "
            "`ohbp device list` shows the available selectors."
        )
    if _evidence(exc, "_ohbp_discovery_failure") and isinstance(exc, TransportError):
        return (
            "no bus operation was attempted; check that the adapter is connected "
            "and accessible, then retry."
        )
    return None


def _recovery_guidance(exc: BaseException) -> str | None:
    if (guidance := _open_guidance(exc)) is not None:
        return guidance
    info = _evidence(exc, "channel_info")
    state = info.state if isinstance(info, (I2cInfo, SpiInfo)) else None
    status = _reported_status(exc)
    if state == 1 or status in (0x0A, 0x15):
        return (
            "stop using the channel. After assessing hardware safety and "
            "outstanding traffic, recover with `ohbp device reset` or reconnect "
            "the adapter."
        )
    if state == 2:
        return "the channel is resetting; wait and check its status before deciding how to proceed."
    if isinstance(exc, SessionMismatchError) or status == 0x0B:
        return (
            "the session may have changed; rediscover the adapter and assess any "
            "previous operation before continuing."
        )
    if status == 0x09:
        return "shared hardware is busy; check other activity before requesting another operation."
    if status in (0x07, 0x13, 0x14):
        return "inspect the bus and attached devices; assess whether another operation is safe."
    if isinstance(exc, CompletionUnknownError):
        if _evidence(exc, "bus_operation_not_submitted"):
            return "assess preparation and earlier work before requesting another operation."
        return (
            "the operation may have executed; assess its effects before "
            "requesting another operation."
        )
    if status in _STATUS_GUIDANCE:
        return _STATUS_GUIDANCE[status]
    if status is not None and status != 0:
        return (
            "check the device status and bus documentation before deciding "
            "whether another operation is safe."
        )
    if isinstance(exc, TransportError):
        return (
            "check the connection and adapter state, and assess any prior "
            "operation before continuing."
        )
    return None
