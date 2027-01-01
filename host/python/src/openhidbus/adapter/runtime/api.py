# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Internal execution contracts and shared values for adapter operations."""

from collections.abc import Callable
from concurrent.futures import Future
from contextlib import AbstractContextManager
from typing import Protocol, TypeVar

from openhidbus.adapter.runtime.reset import (
    ChannelResetAuthorization,
    ChannelResetResult,
    SystemResetAuthorization,
    SystemResetOutcome,
    SystemResetRecoveryTimeout,
)
from openhidbus.errors import SessionMismatchError, TransportError, _attach
from openhidbus.adapter.reports import DeviceIdentity

DEFAULT_TOTAL_WAIT_ALLOWANCE_MS = 31_000
_Snapshot = TypeVar("_Snapshot")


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


class Request(Protocol):
    def encode(self) -> bytes: ...

    def parse_response(self, message: bytes) -> object: ...


class BackendChannel(Protocol):
    """Shared channel context supplied by an opened backend."""

    report_id: int
    max_message_size: int
    operation_ms: int

    def bind_setting(self, name: str, value: object) -> None: ...

    def bind_lifecycle(self, key: object, callback: Callable[[object], None]) -> None: ...

    def shared_bus_state(self, initial: object) -> object: ...

    def exchange(
        self,
        make_request: Callable[[int], Request],
        *,
        verify_info: Callable[[object], None] | None = None,
        recovery_reset: bool = False,
    ) -> object: ...

    def validate_request(self, make_request: Callable[[int], Request]) -> None: ...

    def operation(self) -> AbstractContextManager[None]: ...

    def confirm_info(self, verify: Callable[[], object]) -> None: ...

    def checked_info_read(self, read: Callable[[], _Snapshot]) -> _Snapshot: ...

    def generation(self) -> int: ...

    def take_info_drift(self) -> bool: ...

    def observe_info(self, *, unresolved_reset: bool = False) -> None: ...

    def recover(self, read_status: Callable[[], None], observed: int) -> int: ...

    def fail_session(self, cause: Exception) -> None: ...

    def invalidate(self) -> None: ...


class Backend(Protocol):
    """Contract for one opened backend and its shared protocol runtime."""

    identity: DeviceIdentity

    @property
    def selector(self) -> str: ...

    @property
    def closed(self) -> bool: ...

    def complete_discovery(
        self, eligible_report_ids: frozenset[int], unresolved_resets: frozenset[int]
    ) -> None: ...

    def feature_report(self, report_id: int) -> bytes: ...

    def diagnostic_feature_report(self, report_id: int) -> bytes: ...

    def info_operation(self, report_id: int) -> AbstractContextManager[None]: ...

    def invalidate_info(
        self,
        report_id: int,
        *,
        if_no_pending: bool = False,
        unresolved_reset: bool = False,
    ) -> None: ...

    def fail_identity(self, error: SessionMismatchError) -> None: ...

    def request_system_reset(
        self, authorization: SystemResetAuthorization
    ) -> SystemResetOutcome: ...

    def channel(
        self, report_id: int, max_message_size: int, operation_ms: int
    ) -> BackendChannel: ...

    def close(self, *, native_wait_timeout: float | None = None) -> None: ...


OpenedBackend = Backend


def control_rejected_before_execution(status: object) -> bool:
    return (
        isinstance(status, int)
        and not isinstance(status, bool)
        and status in (0x01, 0x04, 0x05, 0x06, 0x09, 0x0A)
    )


def control_execution_failed(status: object) -> bool:
    return isinstance(status, int) and not isinstance(status, bool) and status in (0x13, 0x14)


__all__ = [
    "Backend",
    "BackendChannel",
    "ChannelResetAuthorization",
    "ChannelResetResult",
    "DEFAULT_TOTAL_WAIT_ALLOWANCE_MS",
    "DiscoveryDeadlineExpired",
    "HidDiscoveryTimeout",
    "InvalidFeatureReportError",
    "OpenedBackend",
    "Request",
    "SystemResetAuthorization",
    "SystemResetOutcome",
    "SystemResetRecoveryTimeout",
    "control_execution_failed",
    "control_rejected_before_execution",
]
