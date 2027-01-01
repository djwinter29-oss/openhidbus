# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Errors exposed by the host API and its transport layer."""

import errno
import logging
from collections.abc import Callable
from concurrent.futures import CancelledError, Future
from typing import TYPE_CHECKING, Literal, TypeVar, overload

if TYPE_CHECKING:
    from openhidbus.ohbp.i2c_channel import I2cClockResult
    from openhidbus.ohbp.i2c_info import I2cInfo
    from openhidbus.ohbp.spi_channel import SpiClockResult, SpiConfigResult
    from openhidbus.ohbp.spi_info import SpiInfo

_logger = logging.getLogger(__name__)

# Evidence is attached to any exception, including interruptions such as
# KeyboardInterrupt, so it uses attributes rather than constructor fields.
# Every name is listed here so the type checker rejects misspelled names.
_EvidenceFlag = Literal[
    "bus_operation_not_submitted",
    "request_not_submitted",
    "_ohbp_status_check_failure",
    "_ohbp_discovery_failure",
    "_ohbp_invalid_adapter_report",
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
_EvidenceName = Literal[_EvidenceFlag, _EvidenceValue, "cleanup_errors", "affected_report_ids"]


def _attach(exc: BaseException, name: _EvidenceName, value: object) -> None:
    setattr(exc, name, value)


def _has_evidence(exc: BaseException, name: _EvidenceName) -> bool:
    return hasattr(exc, name)


@overload
def _evidence(exc: BaseException, name: _EvidenceFlag) -> bool: ...


@overload
def _evidence(exc: BaseException, name: Literal["cleanup_errors"]) -> tuple[BaseException, ...]: ...


@overload
def _evidence(
    exc: BaseException, name: Literal["affected_report_ids"]
) -> tuple[int, ...] | None: ...


@overload
def _evidence(exc: BaseException, name: _EvidenceValue) -> object: ...


def _evidence(exc: BaseException, name: _EvidenceName) -> object:
    if name == "cleanup_errors":
        return tuple(getattr(exc, name, ()))
    if name in (
        "bus_operation_not_submitted",
        "request_not_submitted",
        "_ohbp_status_check_failure",
        "_ohbp_discovery_failure",
        "_ohbp_invalid_adapter_report",
    ):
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

    def __reduce__(self) -> tuple[object, ...]:
        return type(self), self.args, _pickle_state(self)


def _pickle_state(exc: BaseException) -> dict[str, object]:
    """Return attributes for copying or pickling, without process-local markers.

    ``_ohbp_*`` attributes reference live channels and locks; they only guide
    error handling in the raising process.
    """
    return {name: value for name, value in vars(exc).items() if not name.startswith("_ohbp_")}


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


def _invalidate_preserving_error(invalidate: Callable[[], None], primary: BaseException) -> None:
    channel = _evidence(primary, "_ohbp_invalidated_channel")
    if channel is None or channel is not getattr(invalidate, "__self__", None):
        _cleanup_preserving_error(invalidate, primary, action="Channel invalidation")


class SMBusBlockLengthError(OpenHidBusError):
    """A valid count-prefixed result exceeds the SMBus 32-byte block limit."""

    def __init__(self, count: int, data: bytes) -> None:
        self.count = count
        self.data = data
        super().__init__(f"SMBus block length {count} exceeds the 32-byte API limit")

    def __reduce__(self) -> tuple[object, ...]:
        return type(self), (self.count, self.data), _pickle_state(self)


class _BusOSError(OpenHidBusError, OSError):
    """A bus or transport failure that ``smbus2``/``spidev`` callers catch as ``OSError``."""

    def __str__(self) -> str:
        if self.errno is not None and self.strerror is not None:
            return self.strerror
        return super().__str__()


class UnsupportedOperationError(_BusOSError, NotImplementedError):
    """The operation cannot be represented or is not supported (``errno.EOPNOTSUPP``).

    ``smbus2`` and ``spidev`` report unsupported functions as ``OSError``, so
    this is an ``OSError``; it is also a ``NotImplementedError``.
    """

    def __init__(self, message: str) -> None:
        super().__init__(errno.EOPNOTSUPP, message)

    def __reduce__(self) -> tuple[object, ...]:
        return type(self), (self.strerror,), _pickle_state(self)


class TransportError(_BusOSError):
    """Communication with the adapter failed (``errno.EIO``)."""

    def __init__(self, *args: object) -> None:
        if len(args) == 1 and isinstance(args[0], str):
            super().__init__(errno.EIO, args[0])
        else:
            super().__init__(*args)


class NotFoundError(_BusOSError, FileNotFoundError):
    """The requested adapter, channel or chip select does not exist (``errno.ENOENT``).

    ``smbus2`` and ``spidev`` raise ``FileNotFoundError`` for a missing bus
    device node; this subclass keeps that behavior.
    """

    def __init__(self, message: str) -> None:
        super().__init__(errno.ENOENT, message)

    def __reduce__(self) -> tuple[object, ...]:
        return type(self), (self.strerror,), _pickle_state(self)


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


# Linux I2C/SMBus fault codes (Documentation/i2c/fault-codes.rst), limited to
# names that every supported platform's errno module provides.
_STATUS_ERRNO = {
    0x01: errno.EINVAL,
    0x03: errno.EINVAL,
    0x04: errno.EOPNOTSUPP,
    0x05: errno.EINVAL,
    0x06: errno.EINVAL,
    0x07: errno.EBUSY,
    0x09: errno.EBUSY,
    0x10: errno.ENXIO,
    0x12: errno.EAGAIN,
    0x13: errno.ETIMEDOUT,
    0x16: errno.EPROTO,
}


class DeviceError(_BusOSError):
    """A peer reported a failure, including its raw status and progress.

    ``errno`` follows the Linux I²C fault codes, for example ``ENXIO`` for an
    address NACK, and is ``EIO`` where no specific code applies. Status 0x15
    means the adapter did not establish a safe state and the operation's
    outcome is unknown. This is distinct from a lost response.
    """

    def __init__(self, status: int, write_count: int, read_data: bytes = b"") -> None:
        self.status = status
        self.write_count = write_count
        self.read_data = read_data
        message = f"adapter returned status 0x{status:02x}"
        if status == 0x15:
            message += " (outcome unknown; safe state not established)"
        super().__init__(_STATUS_ERRNO.get(status, errno.EIO), message)

    def __reduce__(self) -> tuple[object, ...]:
        # Rebuild from the peer fields so copies keep a consistent errno and message.
        return type(self), (self.status, self.write_count, self.read_data), _pickle_state(self)


def _unknown_channel_error(cause: Exception) -> CompletionUnknownError:
    error = CompletionUnknownError("channel I/O failed; completion is unknown")
    _attach(error, "cleanup_errors", _evidence(cause, "cleanup_errors"))
    names: tuple[_EvidenceName, ...] = (
        "channel_info",
        "control_result",
        "confirmed_clock_result",
        "spi_configuration_result",
        "request_not_submitted",
        "bus_operation_not_submitted",
        "_ohbp_invalidated_channel",
    )
    for name in names:
        if _has_evidence(cause, name):
            _attach(error, name, getattr(cause, name))
    return error


_T = TypeVar("_T")


def _run_channel_operation(operation: Callable[[], _T], invalidate: Callable[[], None]) -> _T:
    """Run a submitted channel call, invalidating the channel if its outcome is unsafe.

    Device and unsupported-operation errors are valid outcomes and keep the
    channel usable; any other exception leaves completion unknown.
    """
    try:
        return operation()
    except (CompletionUnknownError, SessionMismatchError) as exc:
        _invalidate_preserving_error(invalidate, exc)
        raise
    except (DeviceError, UnsupportedOperationError):
        raise
    except CancelledError as exc:
        _invalidate_interrupted_channel(invalidate, exc)
        raise
    except Exception as exc:
        error = _unknown_channel_error(exc)
        _invalidate_preserving_error(invalidate, error)
        raise error from exc
    except BaseException as exc:
        _invalidate_interrupted_channel(invalidate, exc)
        raise


class InvalidFeatureReportError(TransportError):
    """A Feature report has an invalid canonical length or ID."""


class DiscoveryDeadlineExpired(TransportError):
    """An in-progress backend discovery exceeded its deadline."""


class HidDiscoveryTimeout(TransportError):
    """Discovery timed out; completion observes retained late work and cleanup."""

    def __init__(self, completion: Future[None]) -> None:
        super().__init__("HID adapter discovery deadline expired; cleanup may still be pending")
        self.completion = completion
        _attach(self, "_ohbp_discovery_failure", True)
