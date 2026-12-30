# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

from types import SimpleNamespace

import pytest

from openhidbus.errors import TransportError
from openhidbus.session import discovery
from openhidbus.session.discovery import _create_device, _open_diagnostic_handle
from openhidbus.session.native import NativeWorkerBusyError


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


def test_owner_enumeration_failure_keeps_cleanup_error(monkeypatch):
    class _Owner:
        def __init__(self, *module_names):
            pass

        def close(self):
            raise OSError("close failed")

    def fail(owner):
        raise TransportError("enumeration failed")

    monkeypatch.setattr(discovery, "ProcessHidDevice", _Owner)
    monkeypatch.setattr(discovery, "enumerate_candidates", fail)
    with pytest.raises(TransportError, match="enumeration failed") as info:
        discovery._enumerate_in_owner(("hid",))
    assert [str(error) for error in info.value.cleanup_errors] == ["close failed"]
