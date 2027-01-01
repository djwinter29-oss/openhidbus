# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

from types import SimpleNamespace

import pytest

from openhidbus.errors import TransportError
from openhidbus.ohbp import _discovery as discovery
from openhidbus.ohbp import _transport as backend
from openhidbus.ohbp._discovery import _create_device
from openhidbus.ohbp._transport import NativeWorkerBusyError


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
    monkeypatch.setattr(discovery, "enumerate_candidates", enumerate_late)
    monkeypatch.setattr(discovery, "NativeCallPool", Pool)
    with pytest.raises(TransportError, match="after the discovery deadline") as caught:
        discovery.open_backend_until(
            None,
            bus_io=False,
            total_wait_allowance_ms=backend.DEFAULT_TOTAL_WAIT_ALLOWANCE_MS,
            deadline=1.0,
            retain_discovery_deadline=True,
        )
    assert caught.value.__cause__ is failure
    assert caught.value.cleanup_errors == (failure,)
