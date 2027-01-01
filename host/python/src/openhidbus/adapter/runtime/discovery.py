# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""HIDAPI backend discovery and opening."""

import json
import sys
from collections.abc import Callable
from time import monotonic
from typing import TypeVar

from openhidbus.adapter.runtime.api import (
    DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
    HidDiscoveryTimeout,
    InvalidFeatureReportError,
)
from openhidbus.adapter.runtime.backend import (
    _DISCOVERY_TIMEOUT_S,
    HidApiBackend,
    _check_discovery_deadline,
    _close_devices,
    _new_discovery_deadline,
)
from openhidbus.adapter.runtime.channels import validate_total_wait_allowance
from openhidbus.adapter.runtime.native import DeadlineOperation, NativeCallPool
from openhidbus.adapter.runtime.reports import read_feature_report, read_report_descriptor
from openhidbus.errors import (
    NotFoundError,
    OpenHidBusError,
    TransportError,
    UnsupportedOperationError,
    _attach,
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
from openhidbus.adapter.reports import DeviceIdentity
from openhidbus.adapter.reports import _validate_reset_ready
from openhidbus.ohbp.descriptor import read_report_declarations, validate_report_declarations

_Device = TypeVar("_Device")
_T = TypeVar("_T")

_USAGE_PAGE = 0xFF4F
_USAGE = 0x4842
_BUS_TYPE_UNKNOWN = 0
_BUS_TYPE_USB = 1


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


def select_candidate(candidates: list[HidInterface], selector: str | None) -> HidInterface:
    if selector is not None:
        matches = [candidate for candidate in candidates if _selector(candidate) == selector]
        if len(matches) == 1:
            return matches[0]
        raise NotFoundError("selected OHBP HID interface was not found")
    if len(candidates) == 1:
        _selector(candidates[0])
        return candidates[0]
    if not candidates:
        raise NotFoundError("no OHBP HID interfaces were found")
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
) -> HidApiBackend:
    validate_total_wait_allowance(total_wait_allowance_ms)
    if not isinstance(bus_io, bool):
        raise ValueError("bus_io must be a boolean")
    _check_discovery_deadline(deadline)
    if bus_io:
        HidApiBackend._boottime()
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
        candidate = select_candidate(candidates, selector)
        return _open_candidate(
            hid_module,
            candidate,
            deadline,
            bus_io=bus_io,
            total_wait_allowance_ms=total_wait_allowance_ms,
            retain_discovery_deadline=retain_discovery_deadline,
            native_pool=native_pool,
        )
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
