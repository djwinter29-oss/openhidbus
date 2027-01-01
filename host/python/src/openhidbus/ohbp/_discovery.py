# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
# Copyright (c) 2027 Ji Dong

"""OHBP interface discovery, validation and backend opening."""

import json
import sys
from collections.abc import Callable
from concurrent.futures import Future
from threading import Lock
from time import monotonic
from typing import TypeVar

from openhidbus._channels import DEFAULT_TOTAL_WAIT_ALLOWANCE_MS, validate_total_wait_allowance
from openhidbus._hid_io import (
    DeadlineOperation,
    NativeCallPool,
    read_feature_report,
    read_report_descriptor,
)
from openhidbus.backend import (
    _DISCOVERY_TIMEOUT_S,
    HidApiBackend,
    _check_discovery_deadline,
    _close_devices,
    _new_discovery_deadline,
)
from openhidbus.errors import (
    HidDiscoveryTimeout,
    InvalidFeatureReportError,
    NotFoundError,
    OpenHidBusError,
    TransportError,
    UnsupportedOperationError,
    _attach,
    _cleanup_preserving_error,
    _evidence,
)
from openhidbus.hid_transport import (
    HidApiBindingError,
    HidApiEnumerationError,
    HidFilter,
    HidInterface,
    _create_binding_device,
    _load_binding,
    _open_interface_on_device,
    search_interfaces,
)
from openhidbus.hid_transport import (
    _HidApiBinding as HidApiBinding,
)
from openhidbus.hid_transport import (
    _HidDevice as HidDevice,
)
from openhidbus.ohbp.descriptor import read_report_declarations, validate_report_declarations
from openhidbus.ohbp.handle import Adapter
from openhidbus.ohbp.reports import DeviceIdentity, _validate_reset_ready

_Device = TypeVar("_Device")
_T = TypeVar("_T")

_USAGE_PAGE = 0xFF4F
_USAGE = 0x4842
_BUS_TYPE_UNKNOWN = 0
_BUS_TYPE_USB = 1
_adapters: dict[str, Adapter] = {}
_adapter_lock = Lock()
_opening: dict[str, Lock] = {}
_default_selector: str | None = None


def enumerate_candidates(hid_module: HidApiBinding) -> list[HidInterface]:
    try:
        interfaces = search_interfaces(
            HidFilter(usage_page=_USAGE_PAGE, usage=_USAGE),
            binding=hid_module,
        )
    except HidApiEnumerationError as exc:
        raise TransportError(str(exc)) from exc
    except OSError as exc:
        raise TransportError(f"failed to enumerate HID interfaces: {exc}") from exc
    return [
        interface
        for interface in interfaces
        if interface.bus_type in (None, _BUS_TYPE_UNKNOWN, _BUS_TYPE_USB)
    ]


def _selector(interface: HidInterface) -> str:
    try:
        return interface.selector
    except HidApiEnumerationError as exc:
        raise TransportError(str(exc)) from exc


class _NoMatchingAdapter(NotFoundError):
    """Enumeration found no matching interface, rather than a failed open."""


def select_candidate(
    candidates: list[HidInterface], selector: str | None, *, first_match: bool = False
) -> HidInterface:
    if selector is not None:
        matches = [candidate for candidate in candidates if _selector(candidate) == selector]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise _NoMatchingAdapter("selected OHBP HID interface was not found")
        raise NotFoundError("selected OHBP HID interface was not found")
    if candidates and (first_match or len(candidates) == 1):
        _selector(candidates[0])
        return candidates[0]
    if not candidates:
        raise _NoMatchingAdapter("no OHBP HID interfaces were found")
    selectors = ", ".join(json.dumps(_selector(candidate)) for candidate in candidates)
    raise ValueError(
        f"multiple OHBP adapters found; select one with --device or adapter= ({selectors})"
    )


def _load_hid() -> HidApiBinding:
    """Import the platform HIDAPI binding into this process."""
    try:
        return _load_binding()
    except HidApiBindingError as exc:
        name = "hidraw" if sys.platform == "linux" else "hid"
        message = (
            f"the {name} module is not a hidapi binding; check openhidbus installation"
            if exc.incomplete
            else "HID access requires a working hidapi binding; check openhidbus installation"
        )
        raise UnsupportedOperationError(message) from exc


def discover_selectors_until(deadline: float) -> tuple[str, ...]:
    """Enumerate candidates inside a caller-managed bounded discovery operation."""
    _check_discovery_deadline(deadline)
    return tuple(_selector(candidate) for candidate in enumerate_candidates(_load_hid()))


def discover_selectors() -> tuple[str, ...]:
    """List HID interface candidates without opening them."""
    deadline = _new_discovery_deadline()

    def discover() -> tuple[str, ...]:
        try:
            return discover_selectors_until(deadline)
        except BaseException as exc:
            _attach(exc, "_ohbp_discovery_failure", True)
            raise

    return DeadlineOperation(
        deadline,
        discover,
        lambda _: None,
        HidDiscoveryTimeout,
        name="HID discovery",
    ).wait()


def get_adapter(selector: str | None = None) -> Adapter | None:
    """Open the first match; only absence returns None."""
    try:
        return _acquire_adapter(selector, first_match=True)
    except _NoMatchingAdapter as error:
        if _evidence(error, "cleanup_errors"):
            raise
        return None


def open_adapter(
    selector: str | None = None,
    *,
    bus_io: bool = False,
    total_wait_allowance_ms: int = DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
) -> Adapter:
    """Open the only candidate or an exact selector, without retrying failed validation."""
    adapter = _acquire_adapter(
        selector,
        first_match=False,
        bus_io=bus_io,
        total_wait_allowance_ms=total_wait_allowance_ms,
    )
    assert adapter is not None
    return adapter


def _acquire_adapter(
    selector: str | None,
    *,
    first_match: bool,
    bus_io: bool = False,
    total_wait_allowance_ms: int = DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
) -> Adapter:
    global _default_selector
    if selector is not None and (not isinstance(selector, str) or not selector):
        raise ValueError("adapter selector must be a nonempty string")
    validate_total_wait_allowance(total_wait_allowance_ms)
    if not isinstance(bus_io, bool):
        raise ValueError("bus_io must be a boolean")
    deadline = _new_discovery_deadline()
    if bus_io:
        HidApiBackend._boottime()
    with _adapter_lock:
        key = selector if selector is not None else _default_selector if first_match else None
        adapter = _adapters.get(key) if key is not None else None
        if adapter is not None and not adapter.closed:
            _check_cached_adapter(adapter, bus_io, total_wait_allowance_ms, first_match)
            return adapter
    selection = DeadlineOperation(
        deadline,
        lambda: _select_candidate_until(selector, deadline, first_match=first_match),
        lambda selected: selected[2].close(lambda: None),
        HidDiscoveryTimeout,
        name="HID discovery",
    )
    hid_module, candidate, pool = selection.wait()
    selection.completion.result()
    key = _selector(candidate)
    with _adapter_lock:
        gate = _opening.setdefault(key, Lock())
    if not gate.acquire(timeout=max(0.0, deadline - monotonic())):
        completion: Future[None] = Future()
        error = HidDiscoveryTimeout(completion)
        _cleanup_failed_open(pool, lambda: None, error)
        failures = _evidence(error, "cleanup_errors")
        if failures:
            completion.set_exception(failures[0])
        else:
            completion.set_result(None)
        raise error
    try:
        with _adapter_lock:
            adapter = _adapters.get(key)
        if adapter is not None and not adapter.closed:
            pool.close(lambda: None)
            pool.wait_closed(None)
            _check_cached_adapter(adapter, bus_io, total_wait_allowance_ms, first_match)
        else:

            def acquire() -> Adapter:
                backend = _open_candidate(
                    hid_module,
                    candidate,
                    deadline,
                    bus_io=bus_io,
                    total_wait_allowance_ms=total_wait_allowance_ms,
                    retain_discovery_deadline=True,
                    native_pool=pool,
                )
                try:
                    return Adapter(backend, auto_bus_io=first_match)
                except BaseException as exc:
                    _cleanup_preserving_error(backend.close, exc)
                    raise

            adapter = DeadlineOperation(
                deadline,
                acquire,
                lambda opened: opened.close(),
                HidDiscoveryTimeout,
                name="HID discovery",
            ).wait()
            with _adapter_lock:
                _adapters[key] = adapter
        if selector is None and first_match:
            with _adapter_lock:
                _default_selector = key
        return adapter
    finally:
        gate.release()


def _check_cached_adapter(
    adapter: Adapter, bus_io: bool, total_wait_allowance_ms: int, first_match: bool
) -> None:
    if bus_io and not adapter._backend._bus_io:
        raise UnsupportedOperationError(
            "cached adapter is information-only; close it before requesting bus I/O"
        )
    if not first_match and total_wait_allowance_ms != adapter._backend._total_wait_allowance_ms:
        raise ValueError("cached adapter has a different total wait allowance; close it first")


def open_backend(
    selector: str | None = None,
    *,
    bus_io: bool = False,
    total_wait_allowance_ms: int = DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
) -> HidApiBackend:
    """Open read-only or request channel I/O when the backend can prove it safe."""
    validate_total_wait_allowance(total_wait_allowance_ms)
    if not isinstance(bus_io, bool):
        raise ValueError("bus_io must be a boolean")
    deadline = _new_discovery_deadline()
    return DeadlineOperation(
        deadline,
        lambda: open_backend_until(
            selector,
            bus_io=bus_io,
            total_wait_allowance_ms=total_wait_allowance_ms,
            deadline=deadline,
            retain_discovery_deadline=False,
        ),
        lambda backend: backend.close(),
        HidDiscoveryTimeout,
        name="HID discovery",
    ).wait()


def open_backend_until(
    selector: str | None,
    *,
    bus_io: bool,
    total_wait_allowance_ms: int,
    deadline: float,
    retain_discovery_deadline: bool,
    first_match: bool = False,
) -> HidApiBackend:
    validate_total_wait_allowance(total_wait_allowance_ms)
    if not isinstance(bus_io, bool):
        raise ValueError("bus_io must be a boolean")
    _check_discovery_deadline(deadline)
    if bus_io:
        HidApiBackend._boottime()
        _check_discovery_deadline(deadline)
    hid_module, candidate, native_pool = _select_candidate_until(
        selector, deadline, first_match=first_match
    )
    return _open_candidate(
        hid_module,
        candidate,
        deadline,
        bus_io=bus_io,
        total_wait_allowance_ms=total_wait_allowance_ms,
        retain_discovery_deadline=retain_discovery_deadline,
        native_pool=native_pool,
    )


def _select_candidate_until(
    selector: str | None, deadline: float, *, first_match: bool = False
) -> tuple[HidApiBinding, HidInterface, NativeCallPool]:
    _check_discovery_deadline(deadline)
    hid_module = _load_hid()
    _check_discovery_deadline(deadline)
    native_pool = NativeCallPool()
    enumeration_failures: list[BaseException] = []

    def enumerate_binding() -> list[HidInterface]:
        try:
            return enumerate_candidates(hid_module)
        except BaseException as exc:
            enumeration_failures.append(exc)
            raise

    try:
        candidates = native_pool.management.invoke(
            enumerate_binding,
            _DISCOVERY_TIMEOUT_S,
            remaining=lambda: deadline - monotonic(),
        )
        candidate = select_candidate(candidates, selector, first_match=first_match)
        return hid_module, candidate, native_pool
    except BaseException as exc:
        _attach(exc, "_ohbp_discovery_failure", True)
        if not native_pool.closed:
            _cleanup_failed_open(native_pool, lambda: None, exc)
            if enumeration_failures:
                failure = enumeration_failures[0]
                if failure is not exc:
                    errors = _evidence(exc, "cleanup_errors")
                    if not any(error is failure for error in errors):
                        _attach(exc, "cleanup_errors", (*errors, failure))
                elif monotonic() >= deadline:
                    late = TransportError("HID enumeration failed after the discovery deadline")
                    _attach(late, "cleanup_errors", (failure,))
                    raise late from exc
        raise exc


def _open_candidate_path(
    pool: NativeCallPool,
    interface: HidInterface,
    device: HidDevice,
    remaining: Callable[[], float],
) -> None:
    try:
        pool.management.invoke(
            lambda: _open_interface_on_device(device, interface),
            _DISCOVERY_TIMEOUT_S,
            remaining=remaining,
        )
    except OpenHidBusError:
        raise
    except OSError as exc:
        message = f"failed to open HID interface: {exc}"
        if sys.platform == "linux":
            message += "; verify access to the selected /dev/hidraw* node"
        raise TransportError(message) from exc


def _create_device(
    pool: NativeCallPool, factory: Callable[[], _Device], remaining: Callable[[], float]
) -> _Device:
    try:
        return pool.management.invoke(factory, _DISCOVERY_TIMEOUT_S, remaining=remaining)
    except OpenHidBusError:
        raise
    except OSError as exc:
        raise TransportError(f"failed to create HID device: {exc}") from exc


def _cleanup_failed_open(
    pool: NativeCallPool,
    cleanup: Callable[[], None],
    exc: BaseException,
) -> None:
    pool.close(cleanup)
    try:
        pool.wait_closed(None)
    except BaseException as cleanup_error:
        _attach(exc, "cleanup_errors", (*_evidence(exc, "cleanup_errors"), cleanup_error))
    errors = list(_evidence(exc, "cleanup_errors"))
    for error in pool.late_errors:
        if error is not exc and not any(existing is error for existing in errors):
            errors.append(error)
    if errors:
        _attach(exc, "cleanup_errors", tuple(errors))


def _open_candidate(
    hid_module: HidApiBinding,
    candidate: HidInterface,
    deadline: float,
    *,
    bus_io: bool = False,
    total_wait_allowance_ms: int = DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
    retain_discovery_deadline: bool = False,
    native_pool: NativeCallPool,
) -> HidApiBackend:
    _check_discovery_deadline(deadline)
    pool = native_pool
    device: HidDevice | None = None
    created: list[HidDevice] = []

    def new_binding_device() -> HidDevice:
        opened = _create_binding_device(hid_module)
        created.append(opened)
        return opened

    def close_opened() -> None:
        _close_devices(tuple(created))

    def remaining() -> float:
        return deadline - monotonic()

    try:
        device = _create_device(pool, new_binding_device, remaining)
        _open_candidate_path(pool, candidate, device, remaining)
        identity = _identify_opened(pool, device, deadline, bus_io=bus_io)
    except BaseException as exc:
        _cleanup_failed_open(pool, close_opened, exc)
        raise
    assert device is not None
    try:
        return HidApiBackend(
            device,
            identity,
            candidate.path,
            bus_io=bus_io,
            total_wait_allowance_ms=total_wait_allowance_ms,
            discovery_deadline=deadline if retain_discovery_deadline else None,
            native_pool=pool,
        )
    except BaseException as exc:
        _cleanup_failed_open(pool, close_opened, exc)
        raise


def _adapter_report(
    check: Callable[[], _T],
    invalid: tuple[type[Exception], ...] = (TransportError, ValueError),
) -> _T:
    """Run ``check``, marking its ``invalid`` errors as a malformed adapter report."""
    try:
        return check()
    except invalid as exc:
        if isinstance(exc, TransportError):
            _attach(exc, "_ohbp_invalid_adapter_report", True)
            raise
        error = TransportError(str(exc))
        _attach(error, "_ohbp_invalid_adapter_report", True)
        raise error from exc


def _read_adapter_report(
    pool: NativeCallPool, device: HidDevice, report_id: int, remaining: Callable[[], float]
) -> bytes:
    return _adapter_report(
        lambda: pool.management.invoke(
            lambda: read_feature_report(device, report_id),
            _DISCOVERY_TIMEOUT_S,
            remaining=remaining,
        ),
        (InvalidFeatureReportError,),
    )


def _identify_opened(
    pool: NativeCallPool,
    device: HidDevice,
    deadline: float,
    *,
    bus_io: bool,
) -> DeviceIdentity:
    """Admit the opened interface and read its validated Device Identity."""

    def remaining() -> float:
        return deadline - monotonic()

    _check_discovery_deadline(deadline)
    declarations = None
    if bus_io:
        raw = pool.management.invoke(
            lambda: read_report_descriptor(device),
            _DISCOVERY_TIMEOUT_S,
            remaining=remaining,
        )
        declarations = _adapter_report(lambda: read_report_declarations(raw))
    identity = _discover(pool, device, deadline, check_ready=not bus_io)
    if declarations is not None:
        _adapter_report(
            lambda: validate_report_declarations(declarations, identity.report_declarations())
        )
    _check_discovery_deadline(deadline)
    return identity


def _discover(
    pool: NativeCallPool,
    device: HidDevice,
    deadline: float,
    *,
    check_ready: bool = True,
) -> DeviceIdentity:
    def remaining() -> float:
        return deadline - monotonic()

    _check_discovery_deadline(deadline)
    report = _read_adapter_report(pool, device, 0x01, remaining)
    identity = _adapter_report(lambda: DeviceIdentity.from_report(report))
    _check_discovery_deadline(deadline)
    if check_ready:
        status = _read_adapter_report(pool, device, 0x02, remaining)
        _adapter_report(lambda: _validate_reset_ready(status))
        _check_discovery_deadline(deadline)
    return identity
