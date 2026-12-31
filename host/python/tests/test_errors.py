# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

import copy
import errno
import pickle
import threading

import pytest

from openhidbus.backends.hidapi.process import HidProcessError
from openhidbus.errors import (
    CompletionUnknownError,
    DeviceError,
    NotFoundError,
    SMBusBlockLengthError,
    TransportError,
    UnsupportedOperationError,
    _attach,
)


def _state(error):
    return type(error), error.args, str(error), getattr(error, "errno", None), vars(error)


@pytest.mark.parametrize(
    "error",
    [
        DeviceError(0x10, 1, b"\x01"),
        DeviceError(0x15, 0xFFFF),
        TransportError("link lost"),
        CompletionUnknownError("completion unknown"),
        HidProcessError("read", "RuntimeError", ("detail",)),
        SMBusBlockLengthError(40, bytes(40)),
        NotFoundError("chip select is not advertised"),
        UnsupportedOperationError("SMBus PEC is not supported"),
    ],
)
@pytest.mark.parametrize("clone", [copy.copy, lambda e: pickle.loads(pickle.dumps(e))])
def test_errors_survive_copy_and_pickle(error, clone):
    _attach(error, "request_not_submitted", True)

    assert _state(clone(error)) == _state(error)


def test_device_error_copy_keeps_status_errno_and_message():
    clone = copy.copy(DeviceError(0x15, 0))

    assert (clone.status, clone.errno) == (0x15, errno.EIO)
    assert "outcome unknown" in str(clone)


@pytest.mark.parametrize(
    "error",
    [
        DeviceError(0x10, 0),
        TransportError("link lost"),
        HidProcessError("read", "RuntimeError", ("detail",)),
        SMBusBlockLengthError(40, bytes(40)),
    ],
)
def test_errors_with_a_live_channel_marker_still_copy_and_pickle(error):
    # Library raise sites attach the live channel, which holds a lock.
    _attach(error, "_ohbp_invalidated_channel", threading.Lock())
    _attach(error, "request_not_submitted", True)

    for clone in (copy.deepcopy(error), pickle.loads(pickle.dumps(error))):
        assert type(clone) is type(error)
        assert str(clone) == str(error)
        assert clone.request_not_submitted is True
        assert not hasattr(clone, "_ohbp_invalidated_channel")


def test_not_found_error_matches_upstream_missing_device():
    error = NotFoundError("I2C channel is not advertised")

    assert isinstance(error, FileNotFoundError)
    assert error.errno == errno.ENOENT
    assert error.strerror == "I2C channel is not advertised"


def test_unsupported_operation_error_is_caught_as_upstream_os_error():
    error = UnsupportedOperationError("SMBus PEC is not supported")

    assert isinstance(error, OSError)
    assert isinstance(error, NotImplementedError)
    assert error.errno == errno.EOPNOTSUPP
    assert str(error) == "SMBus PEC is not supported"
