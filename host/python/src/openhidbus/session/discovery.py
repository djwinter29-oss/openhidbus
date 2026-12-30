# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""HID adapter discovery and session opening."""

import sys
from collections.abc import Callable
from importlib import import_module
from importlib.util import find_spec
from sys import modules as _imported_modules
from time import monotonic
from typing import TypeVar, cast

from openhidbus.backends.descriptor import (
    read_report_declarations,
    validate_report_declarations,
)
from openhidbus.backends.hidapi import (
    Candidate,
    HidDevice,
    HidModule,
    InvalidFeatureReportError,
    enumerate_candidates,
    read_feature_report,
    read_feature_report_from,
    read_report_descriptor,
    select_candidate,
)
from openhidbus.backends.hidapi_process import ProcessHidDevice
from openhidbus.codecs import DeviceIdentity, _validate_reset_ready
from openhidbus.errors import (
    OpenHidBusError,
    TransportError,
    UnsupportedOperationError,
    _attach,
)
from openhidbus.session.channels import (
    DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
    validate_total_wait_allowance,
)
from openhidbus.session.connection import (
    _DISCOVERY_TIMEOUT_S,
    _NATIVE_FEATURE_TIMEOUT_S,
    HidSession,
    _check_discovery_deadline,
    _close_devices,
    _new_discovery_deadline,
)
from openhidbus.session.native import NativeCallPool

_Device = TypeVar("_Device")
_T = TypeVar("_T")


class _OwnerBinding:
    """A native binding that only an owner process imports.

    Importing a hidapi binding initializes HIDAPI and registers its exit
    handler in the importing process; on macOS that can crash the host when
    it exits.
    """

    def __init__(self, name: str) -> None:
        self.name = name


_HidBinding = HidModule | _OwnerBinding


def _locate_hid(name: str) -> _HidBinding | None:
    """Locate a binding without importing native code into the host process.

    Only a binding without a file, such as an in-memory test double, is used
    in the host.
    """
    if name in _imported_modules:
        module = _imported_modules[name]
        if module is None:
            return None
        if getattr(module, "__file__", None) is not None:
            return _OwnerBinding(name)
        return cast(HidModule, module)
    try:
        spec = find_spec(name)
    except (ImportError, ValueError):
        return None
    if spec is None:
        return None
    if spec.has_location and spec.origin is not None:
        return _OwnerBinding(name)
    try:
        module = import_module(name)
    except ImportError:
        return None
    if getattr(module, "__file__", None) is not None:
        return _OwnerBinding(name)
    return cast(HidModule, module)


def _load_hid() -> _HidBinding:
    # On Linux, the hidapi package's "hid" module uses libusb, which reports no
    # usage page and so finds no adapters; only its "hidraw" module is usable.
    binding = _locate_hid("hidraw" if sys.platform == "linux" else "hid")
    if binding is not None:
        return binding
    raise UnsupportedOperationError(
        "HID access requires the optional hidapi dependency; install openhidbus[hid]"
    )


def _requires_process_hidapi(hid_module: _HidBinding) -> bool:
    return isinstance(hid_module, _OwnerBinding)


def _enumerate(hid_module: _HidBinding) -> list[Candidate]:
    """Enumerate candidates, in an owner process for a native binding.

    Native HIDAPI then never initializes on a host worker thread; on macOS
    that can crash the host process when it exits.
    """
    if isinstance(hid_module, _OwnerBinding):
        return _enumerate_in_owner(hid_module.name)
    return enumerate_candidates(hid_module)


def _enumerate_in_owner(module_name: str) -> list[Candidate]:
    owner = ProcessHidDevice(module_name)
    try:
        candidates = enumerate_candidates(owner)
    except BaseException as exc:
        try:
            owner.close()
        except BaseException as cleanup:
            _attach(exc, "cleanup_errors", (cleanup,))
        raise
    owner.close()
    return candidates


def discover_selectors(*, _deadline: float | None = None) -> tuple[str, ...]:
    """List HID interface candidates without opening them."""
    deadline = monotonic() + _NATIVE_FEATURE_TIMEOUT_S
    if _deadline is not None:
        deadline = min(deadline, _deadline)
    pool = NativeCallPool()
    try:
        candidates = pool.management.invoke(
            lambda: _enumerate(_load_hid()),
            _NATIVE_FEATURE_TIMEOUT_S,
            remaining=lambda: deadline - monotonic(),
        )
        return tuple(candidate.selector for candidate in candidates)
    except BaseException as exc:
        _attach(exc, "_ohbp_discovery_failure", True)
        raise
    finally:
        pool.close(lambda: None)


def open_session(
    selector: str | None = None,
    *,
    unverified_bus_io: bool = False,
    total_wait_allowance_ms: int = DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
    _discovery_deadline: float | None = None,
) -> HidSession:
    """Open read-only or explicitly allow unverified bus I/O."""
    validate_total_wait_allowance(total_wait_allowance_ms)
    if not isinstance(unverified_bus_io, bool):
        raise ValueError("unverified_bus_io must be a boolean")
    if unverified_bus_io:
        HidSession._boottime()
    deadline = _new_discovery_deadline() if _discovery_deadline is None else _discovery_deadline
    _check_discovery_deadline(deadline)
    hid_module = _load_hid()
    _check_discovery_deadline(deadline)
    native_pool = NativeCallPool()
    try:
        candidates = native_pool.management.invoke(
            lambda: _enumerate(hid_module),
            _DISCOVERY_TIMEOUT_S,
            remaining=lambda: deadline - monotonic(),
        )
        candidate = select_candidate(candidates, selector)
        return _open_candidate(
            hid_module,
            candidate,
            deadline,
            bus_io=unverified_bus_io,
            unverified_bus_io=unverified_bus_io,
            total_wait_allowance_ms=total_wait_allowance_ms,
            retain_discovery_deadline=_discovery_deadline is not None,
            native_pool=native_pool,
        )
    except BaseException as exc:
        _attach(exc, "_ohbp_discovery_failure", True)
        native_pool.close(lambda: None)
        raise exc


def _open_candidate_path(
    pool: NativeCallPool,
    path: bytes,
    device: HidDevice,
    remaining: Callable[[], float],
) -> None:
    try:
        pool.management.invoke(
            lambda: device.open_path(path), _DISCOVERY_TIMEOUT_S, remaining=remaining
        )
    except OpenHidBusError:
        raise
    except OSError as exc:
        message = f"failed to open HID interface: {exc}"
        if sys.platform == "linux":
            message += "; verify access to the selected /dev/hidraw* node"
        raise TransportError(message) from exc


def _open_diagnostic_handle(
    pool: NativeCallPool,
    path: bytes,
    new_device: Callable[[], ProcessHidDevice],
    remaining: Callable[[], float],
) -> ProcessHidDevice | None:
    """Open a second owner on the same path, or return None if the OS refuses it."""
    try:
        device = pool.management.invoke(new_device, _DISCOVERY_TIMEOUT_S, remaining=remaining)
    except OpenHidBusError:
        raise
    except OSError:
        return None
    try:
        pool.diagnostic.invoke(
            lambda: device.open_path(path), _DISCOVERY_TIMEOUT_S, remaining=remaining
        )
    except BaseException as exc:
        # The OS may refuse a second handle; failures of our own calls propagate.
        if isinstance(exc, OSError) and not isinstance(exc, OpenHidBusError):
            pool.diagnostic.invoke(
                lambda: _close_devices((device,)), _DISCOVERY_TIMEOUT_S, remaining=remaining
            )
            return None
        try:
            _close_devices((device,))
        except BaseException as cleanup:
            _attach(exc, "cleanup_errors", (cleanup,))
        raise
    return device


def _idle_diagnostic_reader(device: ProcessHidDevice) -> Callable[[int], bytes]:
    def read_diagnostic_feature(report_id: int) -> bytes:
        return read_feature_report_from(device.get_feature_report_if_idle, report_id)

    return read_diagnostic_feature


def _create_device(
    pool: NativeCallPool, factory: Callable[[], _Device], remaining: Callable[[], float]
) -> _Device:
    try:
        return pool.management.invoke(factory, _DISCOVERY_TIMEOUT_S, remaining=remaining)
    except OpenHidBusError:
        raise
    except OSError as exc:
        raise TransportError(f"failed to create HID device: {exc}") from exc


def _open_candidate(
    hid_module: _HidBinding,
    candidate: Candidate,
    deadline: float,
    *,
    bus_io: bool = False,
    unverified_bus_io: bool = False,
    total_wait_allowance_ms: int = DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
    retain_discovery_deadline: bool = False,
    native_pool: NativeCallPool | None = None,
) -> HidSession:
    _check_discovery_deadline(deadline)
    pool = native_pool or NativeCallPool()
    device: HidDevice | None = None
    process_device: ProcessHidDevice | None = None
    diagnostic_device: HidDevice | None = None
    module_name = hid_module.name if isinstance(hid_module, _OwnerBinding) else "hid"

    def new_process_device() -> ProcessHidDevice:
        return ProcessHidDevice(module_name)

    def close_opened() -> None:
        devices = tuple(opened for opened in (device, diagnostic_device) if opened is not None)
        _close_devices(devices)

    def remaining() -> float:
        return deadline - monotonic()

    try:
        if isinstance(hid_module, _OwnerBinding):
            process_device = _create_device(pool, new_process_device, remaining)
            device = process_device
        else:
            device = _create_device(pool, hid_module.device, remaining)
        _open_candidate_path(pool, candidate.path, device, remaining)
        diagnostic_feature_reader: Callable[[int], bytes] | None = None
        if process_device is not None:
            # Some OS/HIDAPI combinations allow only one open handle per path;
            # diagnostics then read only while the main owner is idle.
            diagnostic_device = _open_diagnostic_handle(
                pool, candidate.path, new_process_device, remaining
            )
            if diagnostic_device is None:
                diagnostic_feature_reader = _idle_diagnostic_reader(process_device)
        identity = _identify_opened(pool, device, deadline, bus_io=bus_io)
    except BaseException as exc:
        if device is not None:
            pool.close(close_opened)
        else:
            pool.close(lambda: None)
        try:
            pool.wait_closed(max(0.0, deadline - monotonic()))
        except BaseException as cleanup:
            _attach(exc, "cleanup_errors", (cleanup,))
        raise
    assert device is not None
    try:
        return HidSession(
            device,
            identity,
            candidate.path,
            bus_io=bus_io,
            unverified_bus_io=unverified_bus_io,
            total_wait_allowance_ms=total_wait_allowance_ms,
            discovery_deadline=deadline if retain_discovery_deadline else None,
            native_pool=pool,
            diagnostic_device=diagnostic_device,
            diagnostic_feature_reader=diagnostic_feature_reader,
        )
    except BaseException:
        pool.close(close_opened)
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
        _adapter_report(lambda: validate_report_declarations(declarations, identity))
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
