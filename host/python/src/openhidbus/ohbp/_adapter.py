# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""OHBP adapter acquisition, backend binding and authorized reset recovery."""

from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field, replace
from math import isfinite
from threading import Lock
from time import monotonic, sleep

from openhidbus._channels import DEFAULT_TOTAL_WAIT_ALLOWANCE_MS, HidChannel
from openhidbus._hid_io import DeadlineOperation
from openhidbus.backend import HidApiBackend, _check_discovery_deadline, _new_discovery_deadline
from openhidbus.errors import DiscoveryDeadlineExpired as _DiscoveryDeadlineExpired
from openhidbus.errors import (
    HidDiscoveryTimeout,
    NotFoundError,
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
    _attach,
    _cleanup_preserving_error,
    _evidence,
)
from openhidbus.ohbp._discovery import discover_selectors
from openhidbus.ohbp._discovery import discover_selectors_until as _discover_selectors
from openhidbus.ohbp._discovery import open_backend_until as _open_backend_with_deadline
from openhidbus.ohbp.handle import AdapterHandle
from openhidbus.ohbp.reports import (
    SYSTEM_RESET_PAYLOAD,
    DeviceIdentity,
    SystemStatus,
    _AdapterRebootingError,
    validate_system_reset,
)
from openhidbus.ohbp.reset import (
    SystemResetAuthorization,
    SystemResetOutcome,
    SystemResetRecoveryTimeout,
)


@dataclass(frozen=True)
class AdapterStatus:
    """Opened identity and a fresh System Reset status, without channel INFO."""

    identity: DeviceIdentity
    system_status: SystemStatus


class _ResetRecoveryExpired(TransportError):
    pass


class HidAdapter(AdapterHandle):
    """Full adapter facade over an opened HID backend."""

    def __init__(self, backend: HidApiBackend, *, auto_bus_io: bool = False) -> None:
        self._backend = backend
        self._reset_recovery_active = Lock()
        super().__init__(backend.identity)
        backend.complete_discovery(auto_bus_io=auto_bus_io)

    @property
    def selector(self) -> str:
        return self._backend.selector

    @property
    def status(self) -> AdapterStatus:
        return AdapterStatus(self.identity, self._read_system_status())

    def __enter__(self) -> "HidAdapter":
        if self._backend.closed:
            raise ValueError("adapter is closed")
        return self

    def _reset_device(self, authorization: SystemResetAuthorization) -> SystemResetOutcome:
        """Submit one authorized reboot and keep Output fenced."""
        return self._write_adapter_feature(SYSTEM_RESET_PAYLOAD, authorization=authorization)

    def _write_adapter_feature(
        self,
        payload: bytes,
        *,
        authorization: SystemResetAuthorization | None = None,
    ) -> SystemResetOutcome:
        """Interpret the adapter report and admit only an authorized System Reset."""
        validate_system_reset(payload)
        if not isinstance(authorization, SystemResetAuthorization):
            raise ValueError("validated System Reset authorization is required")
        if not authorization.no_prior_reset_can_arrive:
            raise UnsupportedOperationError(
                "System Reset requires exclusion of every prior reset write"
            )
        if not authorization.board_wide_reset_safe:
            raise UnsupportedOperationError(
                "System Reset requires board-wide physical safety evidence"
            )
        with self._backend._reset_submission():
            identity = self._backend.identity
            try:
                written = self._backend._write_feature_report(b"\x02" + payload)
                if written != 64:
                    raise OSError("short HID Feature write")
            except BaseException as exc:
                return SystemResetOutcome(None, identity.session_id, self.selector, identity, exc)
            return SystemResetOutcome(True, identity.session_id, self.selector, identity)

    def _write_feature(self, report_id: int, payload: bytes) -> object:
        raise UnsupportedOperationError(
            "raw adapter Feature writes are not admitted; use an authorized adapter operation"
        )

    def _read_feature(self, report_id: int, *, diagnostic: bool = False) -> bytes:
        read = self.diagnostic_feature_report if diagnostic else self.feature_report
        return read(report_id)

    def wait_for_device_reset(
        self, outcome: SystemResetOutcome, timeout: float = 5.0
    ) -> "HidAdapter":
        """Wait for a known accepted reset and return a re-identified adapter."""
        if (
            not isinstance(timeout, (int, float))
            or isinstance(timeout, bool)
            or timeout <= 0
            or not isfinite(timeout)
        ):
            raise ValueError("System Reset recovery timeout must be positive")
        if outcome.accepted is not True:
            raise UnsupportedOperationError(
                "System Reset acceptance is unknown; restart cannot be confirmed"
            )
        if outcome.selector is None or outcome.prior_identity is None:
            raise UnsupportedOperationError(
                "System Reset recovery lacks adapter re-identification evidence"
            )
        return _ResetRecovery(self, outcome, monotonic() + timeout).wait()

    def _recover_after_system_reset(
        self,
        outcome: SystemResetOutcome,
        deadline: float,
        record_failure: Callable[[BaseException], None],
    ) -> "HidAdapter":
        self.close()
        assert outcome.selector is not None and outcome.prior_identity is not None
        prior = outcome.prior_identity
        last_error: BaseException | None = None
        while monotonic() < deadline:
            # Re-enumeration can assign a new OS path, so fall back to the only
            # remaining candidate; several candidates cannot be told apart.
            try:
                selectors = _discover_selectors(deadline)
                if monotonic() >= deadline:
                    break
                if outcome.selector in selectors:
                    selector = outcome.selector
                elif len(selectors) == 1:
                    selector = selectors[0]
                elif selectors:
                    raise TransportError(
                        "several adapters are present; the returning adapter cannot be identified"
                    )
                else:
                    raise TransportError("the adapter has not returned")
                adapter = _open_adapter_with_deadline(
                    selector, False, DEFAULT_TOTAL_WAIT_ALLOWANCE_MS, deadline, auto_bus_io=True
                )
            except (
                OSError,
                TransportError,
                SessionMismatchError,
                ValueError,
                UnsupportedOperationError,
                _AdapterRebootingError,
            ) as exc:
                cleanup_errors = _evidence(exc, "cleanup_errors")
                if cleanup_errors:
                    error = TransportError(
                        "System Reset restart was not confirmed; rediscovery cleanup failed"
                    )
                    _attach(error, "cleanup_errors", cleanup_errors)
                    raise error from exc
                if (
                    monotonic() >= deadline
                    and not isinstance(exc, (TimeoutError, _DiscoveryDeadlineExpired))
                    and not isinstance(exc.__cause__, TimeoutError)
                ):
                    raise TransportError(
                        "System Reset restart was not confirmed; late rediscovery failed"
                    ) from exc
                last_error = exc
                record_failure(exc)
                sleep(min(0.05, max(0.0, deadline - monotonic())))
                continue
            current = adapter.identity
            same_adapter = (
                replace(current, session_id=prior.session_id) == prior
                and current.session_id != prior.session_id
            )
            if same_adapter and monotonic() < deadline:
                return adapter
            last_error = TransportError(
                "the adapter returned after the recovery deadline"
                if same_adapter
                else (
                    "the returning adapter reported the prior session ID"
                    if current.session_id == prior.session_id
                    else "the returning adapter does not match the reset candidate"
                )
            )
            record_failure(last_error)
            adapter.close()
            sleep(min(0.05, max(0.0, deadline - monotonic())))
        error = _ResetRecoveryExpired("System Reset restart was not confirmed in time")
        if last_error is not None:
            error.__cause__ = last_error
        raise error

    def feature_report(self, report_id: int) -> bytes:
        return self._backend.feature_report(report_id)

    def diagnostic_feature_report(self, report_id: int) -> bytes:
        return self._backend.diagnostic_feature_report(report_id)

    def _channel(self, report_id: int, max_message_size: int, operation_ms: int) -> HidChannel:
        return self._backend.channel(report_id, max_message_size, operation_ms)

    def _existing_channel(self, report_id: int) -> HidChannel | None:
        return self._backend.existing_channel(report_id)

    def _fail_identity(self, error: SessionMismatchError) -> None:
        self._backend.fail_identity(error)

    def close(self, *, native_wait_timeout: float | None = None) -> None:
        """Close the adapter, optionally bounding native I/O and close coordination waits."""
        try:
            if native_wait_timeout is None:
                self._backend.close()
            else:
                self._backend.close(native_wait_timeout=native_wait_timeout)
        finally:
            if self._backend.closed:
                self._protocol_closed = True


class _ResetRecovery:
    def __init__(self, adapter: HidAdapter, outcome: SystemResetOutcome, deadline: float) -> None:
        self._adapter = adapter
        self._failure_lock = Lock()
        self._last_failure: BaseException | None = None
        self._operation = DeadlineOperation(
            deadline,
            lambda: adapter._recover_after_system_reset(outcome, deadline, self._record_failure),
            lambda result: result.close(),
            self._timeout,
            name="System Reset recovery",
            on_finish=adapter._reset_recovery_active.release,
            ignore_late_error=lambda error: isinstance(error, _ResetRecoveryExpired),
        )
        self.completion = self._operation.completion

    def _timeout(self, completion: Future[None]) -> SystemResetRecoveryTimeout:
        error = SystemResetRecoveryTimeout(completion)
        with self._failure_lock:
            error.__cause__ = self._last_failure
        return error

    def wait(self) -> HidAdapter:
        if not self._adapter._reset_recovery_active.acquire(blocking=False):
            raise UnsupportedOperationError("System Reset recovery is already in progress")
        return self._operation.wait()

    def _record_failure(self, failure: BaseException) -> None:
        with self._failure_lock:
            self._last_failure = failure


@dataclass(eq=False)
class _SharedAdapter:
    """A facade-shared adapter, its facade counts and the lock serializing its open."""

    opening: Lock = field(default_factory=Lock)
    adapter: HidAdapter | None = None
    holders: int = 0
    pending: int = 0


_shared_lock = Lock()
_shared: dict[str, _SharedAdapter] = {}
# Finalizers must not hang garbage collection on a stuck native close.
_FINALIZER_CLOSE_WAIT_S = 2.0


def _facade_adapter(adapter: "AdapterHandle | str | None") -> tuple[AdapterHandle, bool]:
    """Return the adapter for a compatibility facade and whether it is shared.

    Without a selector, the first adapter on the system is used. Facades that
    name the same adapter share one session; release it with
    ``_release_facade_adapter``. Opening one adapter does not delay facades
    that use another.
    """
    if isinstance(adapter, AdapterHandle):
        return adapter, False
    if adapter is not None and not isinstance(adapter, str):
        raise ValueError("adapter must be a selector or an open adapter")
    deadline = _new_discovery_deadline()
    return DeadlineOperation(
        deadline,
        lambda: _acquire_facade_adapter(adapter, deadline),
        lambda result: _release_facade_adapter(result[0]),
        HidDiscoveryTimeout,
        name="HID discovery",
    ).wait()


def _acquire_facade_adapter(adapter: str | None, deadline: float) -> tuple[HidAdapter, bool]:
    key = adapter
    if key is None:
        try:
            selectors = _discover_selectors(deadline)
        except BaseException as exc:
            _attach(exc, "_ohbp_discovery_failure", True)
            raise
        _check_discovery_deadline(deadline)
        if not selectors:
            raise NotFoundError("no OHBP HID interfaces were found")
        key = selectors[0]
    with _shared_lock:
        entry = _shared.setdefault(key, _SharedAdapter())
        entry.pending += 1
    try:
        with entry.opening:
            _check_discovery_deadline(deadline)
            current = entry.adapter
            if current is None or current._backend.closed:
                current = _open_adapter_with_deadline(
                    key,
                    True,
                    DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
                    deadline,
                )
                with _shared_lock:
                    # Holders of a replaced adapter release it directly.
                    entry.adapter, entry.holders = current, 0
            with _shared_lock:
                entry.pending -= 1
                entry.holders += 1
            return current, True
    except BaseException:
        with _shared_lock:
            entry.pending -= 1
            if not entry.holders and not entry.pending and _shared.get(key) is entry:
                del _shared[key]
        raise


def _release_facade_adapter(adapter: AdapterHandle, *, finalizing: bool = False) -> None:
    """Close a shared facade adapter when its last facade releases it.

    A finalizer bounds the close wait so garbage collection cannot hang.
    """
    with _shared_lock:
        for key, entry in _shared.items():
            if entry.adapter is adapter:
                entry.holders -= 1
                if entry.holders or entry.pending:
                    return
                del _shared[key]
                break
    if finalizing:
        adapter.close(native_wait_timeout=_FINALIZER_CLOSE_WAIT_S)
    else:
        adapter.close()


def discover_adapters() -> tuple[str, ...]:
    """List candidate adapter selectors without opening interfaces."""
    return discover_selectors()


def get_adapter(selector: str | None = None) -> HidAdapter | None:
    """Acquire the first match; absence alone returns None."""
    if selector is not None and (not isinstance(selector, str) or not selector):
        raise ValueError("adapter selector must be a nonempty string")
    deadline = _new_discovery_deadline()

    def acquire() -> HidAdapter | None:
        selectors = _discover_selectors(deadline)
        _check_discovery_deadline(deadline)
        if not selectors or selector is not None and selector not in selectors:
            return None
        return _open_adapter_with_deadline(
            selectors[0] if selector is None else selector,
            False,
            DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
            deadline,
            auto_bus_io=True,
        )

    return DeadlineOperation(
        deadline,
        acquire,
        lambda adapter: adapter.close() if adapter is not None else None,
        HidDiscoveryTimeout,
        name="HID discovery",
    ).wait()


def open_adapter(
    selector: str | None = None,
    *,
    bus_io: bool = False,
    total_wait_allowance_ms: int = DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
) -> HidAdapter:
    """Open read-only or request bus I/O from a backend with safety guarantees.

    Without a selector, open the only adapter. No adapters raises NotFoundError;
    multiple adapters require an explicit selector rather than selecting the first.

    Channel operations are rejected unless the backend proves Output/Input
    ordering and a clean host-traffic boundary. This request does not override
    either requirement.
    The total-wait allowance is added to each channel's advertised operation
    time.
    """
    deadline = _new_discovery_deadline()
    return DeadlineOperation(
        deadline,
        lambda: _open_adapter_with_deadline(
            selector,
            bus_io,
            total_wait_allowance_ms,
            deadline,
        ),
        lambda adapter: adapter.close(),
        HidDiscoveryTimeout,
        name="HID discovery",
    ).wait()


def _open_adapter_with_deadline(
    selector: str | None,
    bus_io: bool,
    total_wait_allowance_ms: int,
    deadline: float,
    *,
    auto_bus_io: bool = False,
) -> HidAdapter:
    for attempt in range(3):
        backend = _open_backend_with_deadline(
            selector,
            bus_io=bus_io,
            total_wait_allowance_ms=total_wait_allowance_ms,
            deadline=deadline,
            retain_discovery_deadline=True,
        )
        try:
            return HidAdapter(backend, auto_bus_io=auto_bus_io)
        except SessionMismatchError as exc:
            _cleanup_preserving_error(backend.close, exc)
            if auto_bus_io or attempt == 2 or exc.cleanup_errors:
                raise
            selector = backend.selector
        except BaseException as exc:
            _cleanup_preserving_error(backend.close, exc)
            raise
    raise AssertionError("unreachable discovery retry")
