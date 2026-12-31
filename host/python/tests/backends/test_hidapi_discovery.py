# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

from types import SimpleNamespace

import pytest

from openhidbus.backends import hidapi_backend as backend
from openhidbus.backends import hidapi_discovery as discovery
from openhidbus.backends.hidapi_discovery import _create_device, _open_diagnostic_handle
from openhidbus.errors import TransportError
from openhidbus.backends.native import NativeWorkerBusyError


class _Role:
    def __init__(self, failure=None):
        self.failure = failure

    def invoke(self, action, timeout, *, remaining):
        if self.failure is not None:
            failure, self.failure = self.failure, None
            raise failure
        return action()


class _Device:
    closed = False

    def open_path(self, path):
        pass

    def close(self):
        self.closed = True


@pytest.mark.parametrize(
    ("failure", "refused"),
    [(PermissionError("second handle refused"), True), (NativeWorkerBusyError("busy"), False)],
)
def test_diagnostic_open_only_treats_os_refusal_as_unavailable(failure, refused):
    device = _Device()
    pool = SimpleNamespace(management=_Role(), diagnostic=_Role(failure))
    if refused:
        assert _open_diagnostic_handle(pool, b"path", lambda: device, lambda: 1.0) is None
    else:
        with pytest.raises(NativeWorkerBusyError):
            _open_diagnostic_handle(pool, b"path", lambda: device, lambda: 1.0)
    assert device.closed


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (OSError("no HID backend"), TransportError),
        (NativeWorkerBusyError("busy"), NativeWorkerBusyError),
    ],
)
def test_device_creation_maps_only_foreign_os_errors(failure, expected):
    pool = SimpleNamespace(management=_Role(failure))
    with pytest.raises(expected) as info:
        _create_device(pool, _Device, lambda: 1.0)
    assert (info.value is failure) == (expected is not TransportError)


def test_diagnostic_open_timeout_does_not_close_a_device_in_use():
    device = _Device()
    pool = SimpleNamespace(management=_Role(), diagnostic=_Role(TimeoutError("blocked")))
    with pytest.raises(TimeoutError, match="blocked"):
        _open_diagnostic_handle(pool, b"path", lambda: device, lambda: 1.0)
    assert not device.closed


def test_diagnostic_factory_timeout_is_not_treated_as_open_refusal():
    pool = SimpleNamespace(management=_Role(TimeoutError("blocked")), diagnostic=_Role())
    with pytest.raises(TimeoutError, match="blocked"):
        _open_diagnostic_handle(pool, b"path", _Device, lambda: 1.0)


def test_owner_enumeration_failure_keeps_cleanup_error(monkeypatch):
    class _Owner:
        def __init__(self, module_name):
            pass

        def close(self):
            raise OSError("close failed")

    def fail(owner):
        raise TransportError("enumeration failed")

    monkeypatch.setattr(discovery, "ProcessHidDevice", _Owner)
    monkeypatch.setattr(discovery, "enumerate_candidates", fail)
    with pytest.raises(TransportError, match="enumeration failed") as info:
        discovery._enumerate_in_owner("hid")
    assert [str(error) for error in info.value.cleanup_errors] == ["close failed"]


def test_late_enumeration_error_is_retained_when_call_returns_before_timeout_is_observed(
    monkeypatch,
):
    now = [0.0]
    failure = TransportError("late enumeration failure")

    class Pool:
        closed = False
        management = _Role()
        late_errors = ()

        def close(self, cleanup):
            self.closed = True
            cleanup()

        def wait_closed(self, timeout):
            return True

    def enumerate_late(_binding):
        now[0] = 1.0
        raise failure

    monkeypatch.setattr(discovery, "monotonic", lambda: now[0])
    monkeypatch.setattr(backend, "monotonic", lambda: now[0])
    monkeypatch.setattr(discovery, "_load_hid", lambda: object())
    monkeypatch.setattr(discovery, "_enumerate", enumerate_late)
    monkeypatch.setattr(discovery, "NativeCallPool", Pool)
    with pytest.raises(TransportError, match="after the discovery deadline") as caught:
        discovery._open_backend_with_deadline(
            None,
            bus_io=False,
            total_wait_allowance_ms=backend.DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
            deadline=1.0,
            retain_discovery_deadline=True,
        )
    assert caught.value.__cause__ is failure
    assert caught.value.cleanup_errors == (failure,)
