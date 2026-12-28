# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Errors exposed by the host API and its transport layer."""

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from openhidbus.i2c.channel import I2cClockResult
    from openhidbus.i2c.info import I2cInfo
    from openhidbus.spi.channel import SpiClockResult, SpiConfigResult
    from openhidbus.spi.info import SpiInfo

_logger = logging.getLogger(__name__)


class OpenHidBusError(Exception):
    """Base class for OpenHIDBus errors."""

    cleanup_errors: tuple[Exception, ...] = ()
    channel_info: "I2cInfo | SpiInfo | None" = None
    control_result: object | None = None
    confirmed_clock_result: "I2cClockResult | SpiClockResult | None" = None
    spi_configuration_result: "SpiConfigResult | None" = None
    bus_operation_not_submitted: bool = False


def _cleanup_preserving_error(
    cleanup: Callable[[], None], primary: BaseException | None, *, action: str = "Cleanup"
) -> None:
    try:
        cleanup()
    except Exception as error:
        if primary is None:
            raise
        previous = getattr(primary, "cleanup_errors", ())
        setattr(primary, "cleanup_errors", (*previous, error))
        _logger.error(
            "%s failed (%s); the original exception is preserved",
            action,
            type(error).__name__,
        )


def _invalidate_interrupted_channel(
    invalidate: Callable[[], None], interruption: BaseException
) -> None:
    _invalidate_preserving_error(invalidate, interruption)
    if getattr(interruption, "request_not_submitted", False):
        _logger.warning("Channel operation interrupted before request submission")
    elif hasattr(interruption, "request_result"):
        _logger.warning("Channel operation interrupted; a response was retained")
    else:
        _logger.warning("Channel operation interrupted; completion is unknown")


def _invalidate_preserving_error(
    invalidate: Callable[[], None], primary: BaseException
) -> None:
    channel = getattr(primary, "_ohbp_invalidated_channel", None)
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
    error.cleanup_errors = getattr(cause, "cleanup_errors", ())
    for name in (
        "channel_info", "control_result", "confirmed_clock_result",
        "spi_configuration_result", "request_not_submitted",
        "bus_operation_not_submitted", "_ohbp_invalidated_channel",
    ):
        if hasattr(cause, name):
            setattr(error, name, getattr(cause, name))
    return error
