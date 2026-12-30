# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Errors exposed by the host API and its transport layer."""

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Literal, overload

if TYPE_CHECKING:
    from openhidbus.i2c.channel import I2cClockResult
    from openhidbus.i2c.info import I2cInfo
    from openhidbus.spi.channel import SpiClockResult, SpiConfigResult
    from openhidbus.spi.info import SpiInfo

_logger = logging.getLogger(__name__)

# Evidence is attached to any exception, including interruptions such as
# KeyboardInterrupt, so it uses attributes rather than constructor fields.
# Every name is listed here so the type checker rejects misspelled names.
_EvidenceFlag = Literal[
    "bus_operation_not_submitted",
    "request_not_submitted",
    "_ohbp_status_check_failure",
]
_EvidenceValue = Literal[
    "channel_info",
    "control_result",
    "confirmed_clock_result",
    "spi_configuration_result",
    "request_result",
    "completion_error",
    "write_error",
    "_ohbp_invalidated_channel",
]
_EvidenceName = Literal[
    _EvidenceFlag, _EvidenceValue, "cleanup_errors", "affected_report_ids"
]


def _attach(exc: BaseException, name: _EvidenceName, value: object) -> None:
    setattr(exc, name, value)


def _has_evidence(exc: BaseException, name: _EvidenceName) -> bool:
    return hasattr(exc, name)


@overload
def _evidence(exc: BaseException, name: _EvidenceFlag) -> bool: ...


@overload
def _evidence(
    exc: BaseException, name: Literal["cleanup_errors"]
) -> tuple[BaseException, ...]: ...


@overload
def _evidence(
    exc: BaseException, name: Literal["affected_report_ids"]
) -> tuple[int, ...] | None: ...


@overload
def _evidence(exc: BaseException, name: _EvidenceValue) -> object: ...


def _evidence(exc: BaseException, name: _EvidenceName) -> object:
    if name == "cleanup_errors":
        return tuple(getattr(exc, name, ()))
    if name in ("bus_operation_not_submitted", "request_not_submitted",
                "_ohbp_status_check_failure"):
        return bool(getattr(exc, name, False))
    return getattr(exc, name, None)


def _check_limit(what: str, requested: int, limit_name: str, limit: int) -> None:
    """Reject a request above an advertised channel limit before it is sent."""
    if requested > limit:
        raise ValueError(
            f"{what} is {requested} bytes, above the channel's {limit_name} of "
            f"{limit} bytes; nothing was sent"
        )


class OpenHidBusError(Exception):
    """Base class for OpenHIDBus errors."""

    cleanup_errors: tuple[Exception, ...] = ()
    channel_info: "I2cInfo | SpiInfo | None" = None
    control_result: object | None = None
    confirmed_clock_result: "I2cClockResult | SpiClockResult | None" = None
    spi_configuration_result: "SpiConfigResult | None" = None
    bus_operation_not_submitted: bool = False
    request_not_submitted: bool = False
    completion_error: BaseException | None = None
    write_error: BaseException | None = None


def _cleanup_preserving_error(
    cleanup: Callable[[], None], primary: BaseException | None, *, action: str = "Cleanup"
) -> None:
    try:
        cleanup()
    except Exception as error:
        if primary is None:
            raise
        _attach(primary, "cleanup_errors", (*_evidence(primary, "cleanup_errors"), error))
        _logger.error(
            "%s failed (%s); the original exception is preserved",
            action,
            type(error).__name__,
        )


def _invalidate_interrupted_channel(
    invalidate: Callable[[], None], interruption: BaseException
) -> None:
    _invalidate_preserving_error(invalidate, interruption)
    if _evidence(interruption, "request_not_submitted"):
        _logger.warning("Channel operation interrupted before request submission")
    elif _has_evidence(interruption, "request_result"):
        _logger.warning("Channel operation interrupted; a response was retained")
    else:
        _logger.warning("Channel operation interrupted; completion is unknown")


def _invalidate_preserving_error(
    invalidate: Callable[[], None], primary: BaseException
) -> None:
    channel = _evidence(primary, "_ohbp_invalidated_channel")
    if channel is None or channel is not getattr(invalidate, "__self__", None):
        _cleanup_preserving_error(invalidate, primary, action="Channel invalidation")


class UnsupportedOperationError(OpenHidBusError, NotImplementedError):
    """The operation cannot be represented or is not supported."""


class SMBusBlockLengthError(OpenHidBusError):
    """A valid count-prefixed result exceeds the SMBus 32-byte block limit."""

    def __init__(self, count: int, data: bytes) -> None:
        self.count = count
        self.data = data
        super().__init__(
            f"SMBus block length {count} exceeds the 32-byte API limit"
        )


class TransportError(OpenHidBusError):
    """Communication with the adapter failed."""


class SessionMismatchError(OpenHidBusError):
    """Channel INFO belongs to a different session than Device Identity.

    ``affected_report_ids`` identifies known outstanding channels, if tracked.
    """

    affected_report_ids: tuple[int, ...] = ()


class CompletionUnknownError(TransportError):
    """A submitted operation may have executed and must not be retried blindly.

    ``affected_report_ids`` identifies known outstanding channels, if tracked.
    """

    affected_report_ids: tuple[int, ...] = ()


class DeviceError(OpenHidBusError):
    """A peer reported a failure, including its raw status and progress.

    Status 0x15 means the adapter did not establish a safe state and the
    operation's outcome is unknown. This is distinct from a lost response.
    """

    def __init__(
        self, status: int, write_count: int, read_data: bytes = b""
    ) -> None:
        self.status = status
        self.write_count = write_count
        self.read_data = read_data
        message = f"adapter returned status 0x{status:02x}"
        if status == 0x15:
            message += " (outcome unknown; safe state not established)"
        super().__init__(message)


def _unknown_channel_error(cause: Exception) -> CompletionUnknownError:
    error = CompletionUnknownError("channel I/O failed; completion is unknown")
    _attach(error, "cleanup_errors", _evidence(cause, "cleanup_errors"))
    names: tuple[_EvidenceName, ...] = (
        "channel_info", "control_result", "confirmed_clock_result",
        "spi_configuration_result", "request_not_submitted",
        "bus_operation_not_submitted", "_ohbp_invalidated_channel",
    )
    for name in names:
        if _has_evidence(cause, name):
            _attach(error, name, getattr(cause, name))
    return error
