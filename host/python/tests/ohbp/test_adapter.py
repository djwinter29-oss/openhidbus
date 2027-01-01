# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""OHBP adapter acquisition, lifetime and fail-closed behavior."""

import errno
import gc
import os
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import pytest

from openhidbus import HidDiscoveryTimeout, SystemResetRecoveryTimeout
from openhidbus import _hid_io as native
from openhidbus import backend as connection
from openhidbus._hid_io import NativeWorkerBusyError
from openhidbus.errors import (
    CompletionUnknownError,
    NotFoundError,
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
)
from openhidbus.i2c import SMBus
from openhidbus.ohbp import AdapterHandle, get_adapter
from openhidbus.ohbp import _adapter as facade
from openhidbus.ohbp import _discovery as discovery
from openhidbus.ohbp._adapter import HidAdapter, discover_adapters, open_adapter
from openhidbus.ohbp.codec import StreamHeader, fragment_message
from openhidbus.ohbp.i2c_commands import I2cClock
from openhidbus.ohbp.i2c_host_channel import open_i2c_channel, read_i2c_info
from openhidbus.ohbp.reset import SystemResetAuthorization
from openhidbus.ohbp.spi_channel import SpiSelectEvent
from openhidbus.ohbp.spi_host_channel import open_spi_channel, read_spi_info
from openhidbus.spi import SpiDev
from tests.backend.fakes import FakeHidDevice, install_fake_hid


def test_open_adapter_selects_single_hidapi_interface_and_decodes_identity(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        assert isinstance(adapter, HidAdapter)
        assert isinstance(adapter, AdapterHandle)
        assert adapter.identity.session_id == 42
        assert adapter.identity.i2c_count == 2
        assert adapter.identity.spi_count == 1
        assert adapter.selector == "hid-path-0"
        assert module.handle.path == b"hid-path-0"
    assert module.handle.closed


@pytest.mark.parametrize(
    ("paths", "selector", "expected"),
    [
        ((), None, None),
        ((b"hid-path-0",), None, "hid-path-0"),
        ((b"hid-path-0", b"hid-path-1"), None, "hid-path-0"),
        ((b"hid-path-0", b"hid-path-1"), "hid-path-1", "hid-path-1"),
        ((b"hid-path-0",), "missing", None),
    ],
)
def test_get_adapter_returns_first_match_or_none(monkeypatch, paths, selector, expected):
    module = install_fake_hid(monkeypatch, paths)
    adapter = get_adapter(selector)
    if expected is None:
        assert adapter is None
        assert not module.opened
    else:
        assert isinstance(adapter, AdapterHandle)
        with adapter:
            assert adapter.selector == expected
            assert adapter.get_device_info() == adapter.identity
        assert len(module.opened) == 1
        assert module.handle.closed


@pytest.mark.parametrize("selector", ["", False, 1])
def test_get_adapter_rejects_invalid_selector(monkeypatch, selector):
    module = install_fake_hid(monkeypatch)
    with pytest.raises(ValueError, match="selector"):
        get_adapter(selector)
    assert not module.opened


def test_get_adapter_propagates_first_open_failure_without_trying_next(monkeypatch):
    module = install_fake_hid(monkeypatch, (b"hid-path-0", b"hid-path-1"))

    def denied(path):
        raise PermissionError("denied")

    monkeypatch.setattr(module.handle, "open_path", denied)
    with pytest.raises(TransportError, match="failed to open HID"):
        get_adapter()
    assert len(module.opened) == 1
    assert module.handle.closed
    assert not module.handle.output


def test_get_adapter_does_not_retry_failed_session_validation(monkeypatch):
    module = install_fake_hid(monkeypatch)

    def changed(backend, **kwargs):
        raise SessionMismatchError("session changed")

    monkeypatch.setattr(connection.HidApiBackend, "complete_discovery", changed)
    with pytest.raises(SessionMismatchError, match="session changed"):
        get_adapter()
    assert len(module.opened) == 1
    assert module.handle.closed


def test_get_adapter_keeps_information_available_without_output_guarantees(monkeypatch):
    module = install_fake_hid(monkeypatch)
    module.handle.supports_clean_traffic_boundary = False
    with get_adapter() as adapter:
        assert adapter.get_i2c_info(0).session_id == adapter.identity.session_id
        with pytest.raises(UnsupportedOperationError, match="clean host-traffic boundary"):
            adapter.i2c_read(0, 0x50, 1)
    assert not module.handle.output


def test_handle_close_notifies_bound_spi_coordinator_and_keeps_cleanup_observable(monkeypatch):
    install_fake_hid(monkeypatch)
    events = []

    class Coordinator:
        def prepare_exchange(self, selection):
            pass

        def finish_exchange(self, outcome):
            pass

        def notify(self, event):
            events.append(event)

    coordinator = Coordinator()
    with get_adapter() as adapter:
        mask = adapter.get_spi_info(0).capabilities.cs_high
        adapter.spi_setup(0, mask, external_select_coordinator=coordinator)
        adapter.spi_setup(0, mask, no_external_selects=True)
        with pytest.raises(UnsupportedOperationError, match="already bound"):
            adapter.spi_setup(0, mask, external_select_coordinator=Coordinator())
    assert events == [SpiSelectEvent.SESSION_CLOSE]
    assert adapter.get_spi_cleanup(0) is None
    with pytest.raises(ValueError, match="closed"):
        adapter.spi_read(0, 0, 1)


@pytest.mark.parametrize(
    ("paths", "error", "message"),
    [
        ((), NotFoundError, "no OHBP HID interfaces"),
        ((b"hid-path-0", b"hid-path-1"), ValueError, "multiple OHBP adapters"),
    ],
)
def test_open_without_selector_requires_exactly_one_adapter(monkeypatch, paths, error, message):
    module = install_fake_hid(monkeypatch, paths)
    with pytest.raises(error, match=message):
        open_adapter()
    assert module.opened == []


def test_explicit_selector_opens_requested_adapter_among_multiple(monkeypatch):
    module = install_fake_hid(monkeypatch, (b"hid-path-0", b"hid-path-1"))
    with open_adapter("hid-path-1") as adapter:
        assert adapter.selector == "hid-path-1"
        assert module.handle.path == b"hid-path-1"
        assert adapter._read_adapter_feature() == module.handle.features[0x01]
    assert module.handle.closed


def test_named_feature_reads_use_identity_report_mapping(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        assert adapter._read_adapter_feature() == module.handle.features[0x01]
        assert adapter._read_system_status() == 0
        assert adapter._read_i2c_channel_feature(1) == module.handle.features[0x22]
        assert adapter._read_spi_channel_feature(0) == module.handle.features[0x40]
        assert adapter._read_i2c_channel_feature(0, diagnostic=True) == module.handle.features[0x20]
        with pytest.raises(NotFoundError, match="not advertised"):
            adapter._read_spi_channel_feature(1)
        with pytest.raises(ValueError, match="invalid"):
            adapter._read_i2c_channel_feature(True)


def test_named_feature_write_cannot_bypass_reset_authorization(monkeypatch):
    module = install_fake_hid(monkeypatch)
    payload = b"\x01" + bytes(62)
    with open_adapter() as adapter:
        with pytest.raises(ValueError, match="authorization"):
            adapter._write_adapter_feature(payload)
        with pytest.raises(ValueError, match="payload"):
            adapter._write_adapter_feature(
                bytes(63), authorization=SystemResetAuthorization(True, True)
            )
        assert module.handle.feature_output == []
        outcome = adapter._write_adapter_feature(
            payload, authorization=SystemResetAuthorization(True, True)
        )
        assert outcome.accepted is True
        assert module.handle.feature_output == [b"\x02" + payload]


def test_raw_protocol_feature_write_cannot_bypass_adapter_authorization(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        with pytest.raises(UnsupportedOperationError, match="authorized adapter operation"):
            AdapterHandle._write_adapter_feature(adapter, b"\x01" + bytes(62))
        assert module.handle.feature_output == []


@pytest.mark.parametrize("spi", [False, True])
def test_channel_send_rejects_factories_and_mutable_input_before_output(monkeypatch, spi):
    module = install_fake_hid(monkeypatch)
    with open_adapter(bus_io=True) as adapter:
        send = adapter._send_spi_channel if spi else adapter._send_i2c_channel
        for command_stream in (lambda seq: I2cClock(seq, 100_000), bytearray(10)):
            with pytest.raises(ValueError, match="command_stream must be bytes"):
                send(0, command_stream)
        assert module.handle.output == []


@pytest.mark.parametrize("spi", [False, True])
def test_raw_channel_send_assigns_sequence_and_returns_wire_response(monkeypatch, spi):
    module = install_fake_hid(monkeypatch)
    responses = deque()
    command = 0x40 if spi else 0x20
    command_stream = StreamHeader(99, command, 0, 1, 1, 0).encode() + b"x"

    def write(report):
        module.handle.output.append(bytes(report))
        header = StreamHeader.decode(report[4 : 4 + report[3]])
        response = StreamHeader(header.seq, header.cmd, 0, 1, 1, header.target).encode() + b"Q"
        responses.extend(fragment_message(report[0], response, 256))
        return len(report)

    module.handle.write = write
    module.handle.read = lambda size, timeout_ms: responses.popleft()
    with open_adapter(bus_io=True) as adapter:
        read_feature = module.handle.get_feature_report
        info_reads = []

        def read(report_id, size):
            info_reads.append(report_id)
            return read_feature(report_id, size)

        module.handle.get_feature_report = read
        send = adapter._send_spi_channel if spi else adapter._send_i2c_channel
        response = send(0, command_stream)
        header = StreamHeader.decode(response)
        assert header.seq != 99
        assert header.cmd == command
        assert response[10:] == b"Q"
        assert len(module.handle.output) == 1
        assert module.handle.output[0][0] == (0x41 if spi else 0x21)
        assert StreamHeader.decode(command_stream).seq == 99
        second = send(0, command_stream)
        assert StreamHeader.decode(second).seq != header.seq
        assert second[10:] == b"Q"
        assert info_reads == [0x40 if spi else 0x20]
        assert len(module.handle.output) == 2


@pytest.mark.parametrize("spi", [False, True])
def test_raw_channel_send_rejects_reset_and_wrong_family_before_output(monkeypatch, spi):
    module = install_fake_hid(monkeypatch)
    with open_adapter(bus_io=True) as adapter:
        send = adapter._send_spi_channel if spi else adapter._send_i2c_channel
        for command in (0x42, 0x20) if spi else (0x22, 0x40):
            with pytest.raises(ValueError, match="invalid channel command"):
                send(0, StreamHeader(1, command, 0, 0, 0, 0).encode())
        with pytest.raises(TransportError, match="short"):
            send(0, b"")
        assert module.handle.output == []


def test_raw_channel_send_preserves_read_only_output_refusal(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter, pytest.raises(UnsupportedOperationError):
        adapter._send_i2c_channel(0, StreamHeader(1, 0x20, 0, 0, 0, 0).encode())
    assert module.handle.output == []


@pytest.mark.parametrize("status", [0x13, 0x14])
def test_raw_channel_failure_returns_peer_status_and_fences_further_output(monkeypatch, status):
    module = install_fake_hid(monkeypatch)
    responses = deque()

    def write(report):
        module.handle.output.append(bytes(report))
        header = StreamHeader.decode(report[4 : 4 + report[3]])
        response = StreamHeader(header.seq, header.cmd, status, 0, 0, 0).encode()
        responses.extend(fragment_message(0x21, response, 256))
        return len(report)

    module.handle.write = write
    module.handle.read = lambda size, timeout_ms: responses.popleft()
    with open_adapter(bus_io=True) as adapter:
        command_stream = StreamHeader(99, 0x20, 0, 0, 0, 0).encode()
        assert StreamHeader.decode(adapter._send_i2c_channel(0, command_stream)).status == status
        with pytest.raises(TransportError):
            adapter._send_i2c_channel(0, command_stream)
        assert len(module.handle.output) == 1


@pytest.mark.parametrize("post_check_fails", [False, True])
def test_raw_clock_confirms_info_and_preserves_response_on_failure(monkeypatch, post_check_fails):
    module = install_fake_hid(monkeypatch)
    responses = deque()
    clock_bytes = (400_000).to_bytes(4, "little")
    response = b""

    def write(report):
        nonlocal response
        module.handle.output.append(bytes(report))
        header = StreamHeader.decode(report[4 : 4 + report[3]])
        response = StreamHeader(header.seq, 0x21, 0, 0, 0, 0).encode() + clock_bytes
        feature = bytearray(module.handle.features[0x20])
        feature[8:12] = clock_bytes
        module.handle.features[0x20] = bytes(feature)
        responses.extend(fragment_message(0x21, response, 256))
        return len(report)

    module.handle.write = write
    module.handle.read = lambda size, timeout_ms: responses.popleft()
    with open_adapter(bus_io=True) as adapter:
        read = module.handle.get_feature_report
        info_reads = 0

        def read_feature(report_id, size):
            nonlocal info_reads
            if report_id == 0x20:
                info_reads += 1
                if post_check_fails and info_reads == 3:
                    raise OSError("post-command INFO unavailable")
            return read(report_id, size)

        module.handle.get_feature_report = read_feature
        command_stream = StreamHeader(99, 0x21, 0, 0, 0, 0).encode() + clock_bytes
        if post_check_fails:
            with pytest.raises(TransportError) as caught:
                adapter._send_i2c_channel(0, command_stream)
            assert caught.value.request_result == response
        else:
            assert adapter._send_i2c_channel(0, command_stream) == response
            assert info_reads == 3
            assert adapter.get_i2c_info(0).clock_hz == 400_000
        assert info_reads == (3 if post_check_fails else 4)
        assert len(module.handle.output) == 1


@pytest.mark.parametrize("stage", ["binding", "factory", "open", "cleanup"])
@pytest.mark.parametrize("acquire", [open_adapter, get_adapter])
def test_ordinary_discovery_deadline_retains_late_work(monkeypatch, stage, acquire):
    module = install_fake_hid(monkeypatch)
    monkeypatch.setattr(connection, "_DISCOVERY_TIMEOUT_S", 0.1)
    entered = threading.Event()
    release = threading.Event()

    def block():
        entered.set()
        release.wait(5)

    if stage == "binding":
        original = discovery._load_hid

        def load():
            block()
            return original()

        monkeypatch.setattr(discovery, "_load_hid", load)
    elif stage == "factory":
        original = module.device

        def create():
            block()
            return original()

        monkeypatch.setattr(module, "device", create)
    elif stage == "open":
        original = module.handle.open_path

        def open_path(path):
            block()
            original(path)

        monkeypatch.setattr(module.handle, "open_path", open_path)
    else:
        original = module.handle.close

        def close():
            block()
            original()

        monkeypatch.setattr(module.handle, "close", close)
        monkeypatch.setattr(
            module.handle, "get_feature_report", lambda *_: (_ for _ in ()).throw(OSError("read"))
        )

    started = time.monotonic()
    try:
        with pytest.raises(HidDiscoveryTimeout) as caught:
            acquire()
        assert entered.is_set()
        assert time.monotonic() - started < 0.6
        assert not caught.value.completion.done()
        assert not caught.value.completion.cancel()
    finally:
        release.set()
    with pytest.raises((TransportError, TimeoutError, OSError)):
        caught.value.completion.result(timeout=2)
    if stage != "binding":
        assert module.handle.closed
    assert not module.handle.output


def test_ordinary_discovery_reports_late_cleanup_failure(monkeypatch):
    module = install_fake_hid(monkeypatch)
    monkeypatch.setattr(connection, "_DISCOVERY_TIMEOUT_S", 0.1)
    entered = threading.Event()
    release = threading.Event()
    original = module.handle.open_path

    def open_path(path):
        entered.set()
        release.wait(5)
        original(path)

    def close():
        raise OSError("late close failed")

    monkeypatch.setattr(module.handle, "open_path", open_path)
    monkeypatch.setattr(module.handle, "close", close)
    try:
        with pytest.raises(HidDiscoveryTimeout) as caught:
            open_adapter()
        assert entered.is_set()
    finally:
        release.set()
    with pytest.raises(TransportError) as late:
        caught.value.completion.result(timeout=2)
    assert "late close failed" in str(late.value.cleanup_errors[0].__cause__)


def test_ordinary_discovery_reports_late_factory_failure(monkeypatch):
    module = install_fake_hid(monkeypatch)
    monkeypatch.setattr(connection, "_DISCOVERY_TIMEOUT_S", 0.1)
    entered = threading.Event()
    release = threading.Event()

    def create():
        entered.set()
        release.wait(5)
        raise OSError("late factory failure")

    monkeypatch.setattr(module, "device", create)
    try:
        with pytest.raises(HidDiscoveryTimeout) as caught:
            open_adapter()
        assert entered.is_set()
    finally:
        release.set()
    with pytest.raises(TransportError) as late:
        caught.value.completion.result(timeout=2)
    failures = (late.value.__cause__, *late.value.cleanup_errors)
    assert any("late factory failure" in str(error) for error in failures)


@pytest.mark.parametrize("operation", [discovery.open_backend, discover_adapters])
def test_raw_session_and_listing_bound_binding_loading(monkeypatch, operation):
    install_fake_hid(monkeypatch)
    monkeypatch.setattr(connection, "_DISCOVERY_TIMEOUT_S", 0.1)
    entered = threading.Event()
    release = threading.Event()
    original = discovery._load_hid

    def load():
        entered.set()
        release.wait(5)
        return original()

    monkeypatch.setattr(discovery, "_load_hid", load)
    try:
        with pytest.raises(HidDiscoveryTimeout) as caught:
            operation()
        assert entered.is_set()
        assert not caught.value.completion.done()
    finally:
        release.set()
    if operation is discover_adapters:
        caught.value.completion.result(timeout=2)
    else:
        with pytest.raises(TransportError, match="deadline expired"):
            caught.value.completion.result(timeout=2)


def test_facade_selection_and_open_share_the_discovery_deadline(monkeypatch):
    module = install_fake_hid(monkeypatch)
    monkeypatch.setattr(connection, "_DISCOVERY_TIMEOUT_S", 0.3)
    entered = threading.Event()
    release = threading.Event()
    enumerate_selectors = facade._discover_selectors
    open_path = module.handle.open_path

    def select(deadline):
        time.sleep(0.15)
        return enumerate_selectors(deadline)

    def open_blocked(path):
        entered.set()
        release.wait(5)
        open_path(path)

    monkeypatch.setattr(facade, "_discover_selectors", select)
    monkeypatch.setattr(module.handle, "open_path", open_blocked)
    started = time.monotonic()
    try:
        with pytest.raises(HidDiscoveryTimeout) as caught:
            SMBus(0)
        assert entered.is_set()
        assert 0.2 <= time.monotonic() - started < 1.5
    finally:
        release.set()
    with pytest.raises(TransportError):
        caught.value.completion.result(timeout=2)
    assert module.handle.closed
    assert not facade._shared


def test_ordinary_discovery_default_deadline_is_ten_seconds(monkeypatch):
    install_fake_hid(monkeypatch)
    entered = threading.Event()
    release = threading.Event()
    original = discovery._load_hid

    def load():
        entered.set()
        release.wait(15)
        return original()

    monkeypatch.setattr(discovery, "_load_hid", load)
    started = time.monotonic()
    try:
        with pytest.raises(HidDiscoveryTimeout) as caught:
            open_adapter()
        assert entered.is_set()
        assert 9 <= time.monotonic() - started < 13
        assert not caught.value.completion.done()
    finally:
        release.set()
    with pytest.raises(TransportError, match="deadline expired"):
        caught.value.completion.result(timeout=2)


def test_discovery_worker_capacity_stays_reserved_until_late_work_finishes(monkeypatch):
    install_fake_hid(monkeypatch)
    monkeypatch.setattr(connection, "_DISCOVERY_TIMEOUT_S", 0.03)
    entered = threading.Semaphore(0)
    release = threading.Event()
    original = discovery._load_hid

    def load():
        entered.release()
        release.wait(5)
        return original()

    monkeypatch.setattr(discovery, "_load_hid", load)
    pending = []
    try:
        for _ in range(4):
            with pytest.raises(HidDiscoveryTimeout) as caught:
                open_adapter()
            assert entered.acquire(timeout=1)
            pending.append(caught.value.completion)
        with pytest.raises(TransportError, match="capacity is exhausted"):
            open_adapter()
    finally:
        release.set()
    for completion in pending:
        with pytest.raises(TransportError, match="deadline expired"):
            completion.result(timeout=2)


@pytest.mark.parametrize("version", [None, "0.15.0", "0.16.0", "0.17.0", "1.0.0"])
def test_native_binding_of_any_version_is_used_in_host_process(monkeypatch, version):
    module = install_fake_hid(monkeypatch)
    if version is not None:
        module.__version__ = version
    with open_adapter() as adapter:
        assert adapter._backend._device is module.handle
        assert module.opened == [module.handle]
    assert module.handle.closed


def test_binding_without_report_descriptor_api_fails_before_writing(monkeypatch):
    module = install_fake_hid(monkeypatch)
    device = FakeHidDevice()

    def missing_descriptor_api():
        raise AttributeError("get_report_descriptor")

    device.get_report_descriptor = missing_descriptor_api
    monkeypatch.setattr(module, "device", lambda: device)

    with open_adapter() as adapter, pytest.raises(TransportError, match="hidapi 0.15 or later"):
        adapter.device_reset(SystemResetAuthorization(True, True))
    assert device.feature_output == []


def test_diagnostic_feature_read_uses_the_open_backend_handle(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        assert adapter._backend._device is module.handle
        assert adapter.diagnostic_feature_report(0x20)[0] == 0x20


def test_diagnostic_feature_read_is_not_started_while_device_is_busy(monkeypatch):
    module = install_fake_hid(monkeypatch)
    entered = threading.Event()
    release = threading.Event()
    original = module.handle.get_feature_report
    should_block = False

    def blocked_read(report_num, max_length):
        if should_block:
            entered.set()
            release.wait(2)
        return original(report_num, max_length)

    with open_adapter() as adapter:
        monkeypatch.setattr(module.handle, "get_feature_report", blocked_read)
        should_block = True
        results = []
        reader = threading.Thread(target=lambda: results.append(adapter.feature_report(0x20)))
        reader.start()
        try:
            assert entered.wait(1)
            with pytest.raises(NativeWorkerBusyError, match="not attempted"):
                adapter.diagnostic_feature_report(0x20)
        finally:
            release.set()
        reader.join(timeout=2)
        assert not reader.is_alive()
        assert results == [module.handle.features[0x20]]


def test_adapter_close_passes_native_wait_timeout(monkeypatch):
    install_fake_hid(monkeypatch)
    adapter = open_adapter()
    original_close = adapter._backend.close
    calls = []

    def close(*, native_wait_timeout=None):
        calls.append(native_wait_timeout)
        original_close(native_wait_timeout=native_wait_timeout)

    monkeypatch.setattr(adapter._backend, "close", close)
    adapter.close(native_wait_timeout=0.25)
    assert calls == [0.25]


def test_bus_open_requires_suspend_inclusive_clock(monkeypatch):
    module = install_fake_hid(monkeypatch)
    monkeypatch.setattr(connection, "time", SimpleNamespace())
    with pytest.raises(UnsupportedOperationError, match="suspend-inclusive"):
        open_adapter(bus_io=True)
    assert module.opened == []
    with open_adapter() as adapter:
        assert adapter.identity.session_id == 42


def test_fake_adapter_does_not_depend_on_host_suspend_inclusive_clock(monkeypatch):
    monkeypatch.delattr(time, "CLOCK_BOOTTIME", raising=False)
    module = install_fake_hid(monkeypatch)
    with open_adapter(bus_io=True):
        assert module.opened == [module.handle]
    assert module.handle.closed


def test_adapter_system_reset_is_explicit_and_never_repeated(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        outcome = adapter.device_reset(
            SystemResetAuthorization(
                no_prior_reset_can_arrive=True,
                board_wide_reset_safe=True,
            )
        )
        assert outcome.accepted is True
        assert outcome.error is None
        assert module.handle.feature_output == [bytes((0x02, 0x01)) + bytes(62)]
        with pytest.raises(UnsupportedOperationError, match="already owned"):
            adapter.device_reset(SystemResetAuthorization(True, True))


@pytest.mark.parametrize("platform", ["linux", "win32", "darwin"])
def test_hidapi_system_reset_is_admitted_on_each_platform(monkeypatch, platform):
    install_fake_hid(monkeypatch)
    for module_under_test in (connection, discovery):
        monkeypatch.setattr(module_under_test, "sys", SimpleNamespace(platform=platform))

    with open_adapter() as adapter:
        outcome = adapter.device_reset(SystemResetAuthorization(True, True))
        device = adapter._backend._device
        assert outcome.accepted is True
        assert device.feature_output == [bytes((0x02, 0x01)) + bytes(62)]
        assert device.output == []


def test_system_reset_rejects_mismatched_descriptor_before_writing(monkeypatch):
    module = install_fake_hid(monkeypatch)
    descriptor = module.handle.get_report_descriptor()
    module.handle.get_report_descriptor = lambda: descriptor.replace(
        bytes((0x85, 0x02, 0x09, 0x07)), bytes((0x85, 0x02, 0x09, 0x06))
    )

    with open_adapter() as adapter, pytest.raises(TransportError, match="0x02"):
        adapter.device_reset(SystemResetAuthorization(True, True))
    assert module.handle.feature_output == []


def test_adapter_system_reset_requires_exclusive_board_evidence(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        with pytest.raises(UnsupportedOperationError, match="prior"):
            adapter.device_reset(SystemResetAuthorization(False, True))
        with pytest.raises(UnsupportedOperationError, match="board-wide"):
            adapter.device_reset(SystemResetAuthorization(True, False))
    assert module.handle.feature_output == []


def test_system_reset_notifies_external_select_owner(monkeypatch):
    class Coordinator:
        def __init__(self):
            self.events = []

        def prepare_exchange(self, selection):
            raise AssertionError("no exchange expected")

        def finish_exchange(self, outcome):
            raise AssertionError("no exchange expected")

        def notify(self, event):
            self.events.append(event)

    install_fake_hid(monkeypatch)
    coordinator = Coordinator()
    with open_adapter(bus_io=True) as adapter:
        channel = open_spi_channel(
            adapter,
            0,
            0,
            external_select_coordinator=coordinator,
        )
        adapter.device_reset(SystemResetAuthorization(True, True))
        assert coordinator.events == [SpiSelectEvent.SYSTEM_RESET]
        channel.close()
    assert SpiSelectEvent.SESSION_CLOSE in coordinator.events


def test_system_reset_recovery_reopens_and_reidentifies(monkeypatch):
    install_fake_hid(monkeypatch)
    adapter = open_adapter()
    outcome = adapter.device_reset(SystemResetAuthorization(True, True))

    returned = adapter.wait_for_device_reset(outcome, timeout=0.25)

    assert returned.identity.session_id != adapter.identity.session_id
    assert returned.selector == adapter.selector
    returned.close()


def test_system_reset_recovery_follows_a_changed_node_path(monkeypatch):
    module = install_fake_hid(monkeypatch)
    adapter = open_adapter()
    outcome = adapter.device_reset(SystemResetAuthorization(True, True))
    module.devices = (b"hid-path-1",)

    with adapter.wait_for_device_reset(outcome, timeout=0.25) as returned:
        assert returned.selector == "hid-path-1"
        assert returned.identity.session_id != outcome.prior_session_id


def test_system_reset_recovery_retries_a_discovery_session_change(monkeypatch):
    from openhidbus.ohbp import _adapter as facade

    install_fake_hid(monkeypatch)
    adapter = open_adapter()
    outcome = adapter.device_reset(SystemResetAuthorization(True, True))
    reopen = facade._open_adapter_with_deadline
    calls = []

    def changing_once(selector, *args, **kwargs):
        calls.append(selector)
        if len(calls) == 1:
            raise SessionMismatchError("session changed during discovery")
        return reopen(selector, *args, **kwargs)

    monkeypatch.setattr(facade, "_open_adapter_with_deadline", changing_once)

    with adapter.wait_for_device_reset(outcome, timeout=0.5) as returned:
        assert returned.identity.session_id != outcome.prior_session_id
    assert len(calls) == 2


def test_system_reset_recovery_waits_for_ready_after_rebooting(monkeypatch):
    module = install_fake_hid(monkeypatch)
    adapter = open_adapter()
    outcome = adapter.device_reset(SystemResetAuthorization(True, True))
    read_feature = module.handle.get_feature_report
    status_reads = 0

    def rebooting_once(report_id, length):
        nonlocal status_reads
        if report_id == 0x02:
            status_reads += 1
            if status_reads == 1:
                return list(bytes((0x02, 0x01)) + bytes(62))
        return read_feature(report_id, length)

    monkeypatch.setattr(module.handle, "get_feature_report", rebooting_once)
    with adapter.wait_for_device_reset(outcome, timeout=0.5) as returned:
        assert returned.identity.session_id != outcome.prior_session_id
    assert status_reads >= 2


def test_system_reset_recovery_reports_rebooting_at_deadline(monkeypatch):
    module = install_fake_hid(monkeypatch)
    adapter = open_adapter()
    outcome = adapter.device_reset(SystemResetAuthorization(True, True))
    module.handle.features[0x02] = bytes((0x02, 0x01)) + bytes(62)

    with pytest.raises(SystemResetRecoveryTimeout, match="not confirmed") as caught:
        adapter.wait_for_device_reset(outcome, timeout=0.1)
    assert "adapter is rebooting" in str(caught.value.__cause__)


def test_system_reset_recovery_stops_when_rebooting_candidate_cleanup_fails(monkeypatch):
    module = install_fake_hid(monkeypatch)
    adapter = open_adapter()
    outcome = adapter.device_reset(SystemResetAuthorization(True, True))
    read_feature = module.handle.get_feature_report
    status_reads = 0

    def failed_close():
        raise OSError("close failed")

    def rebooting(report_id, length):
        nonlocal status_reads
        if report_id == 0x02:
            status_reads += 1
            monkeypatch.setattr(module.handle, "close", failed_close)
            return list(bytes((0x02, 0x01)) + bytes(62))
        return read_feature(report_id, length)

    monkeypatch.setattr(module.handle, "get_feature_report", rebooting)
    with pytest.raises(TransportError, match="cleanup failed") as caught:
        adapter.wait_for_device_reset(outcome, timeout=0.5)
    assert status_reads == 1
    assert caught.value.__cause__.cleanup_errors


def test_system_reset_recovery_rejects_different_identity(monkeypatch):
    module = install_fake_hid(monkeypatch)
    adapter = open_adapter()
    outcome = adapter.device_reset(SystemResetAuthorization(True, True))
    identity = bytearray(module.handle.features[0x01])
    identity[8:16] = b"OTHER\0\0\0"
    module.handle.features[0x01] = bytes(identity)

    with pytest.raises(TransportError, match="not confirmed") as caught:
        adapter.wait_for_device_reset(outcome, timeout=0.1)
    assert "does not match the reset candidate" in str(caught.value.__cause__)


def test_system_reset_recovery_refuses_ambiguous_changed_paths(monkeypatch):
    module = install_fake_hid(monkeypatch)
    adapter = open_adapter()
    outcome = adapter.device_reset(SystemResetAuthorization(True, True))
    module.devices = (b"hid-path-1", b"hid-path-2")
    opened_before = len(module.opened)

    with pytest.raises(TransportError, match="not confirmed") as caught:
        adapter.wait_for_device_reset(outcome, timeout=0.1)

    assert "several adapters" in str(caught.value.__cause__)
    assert len(module.opened) == opened_before


def test_system_reset_recovery_deadline_bounds_blocked_discovery(monkeypatch):
    install_fake_hid(monkeypatch)
    adapter = open_adapter()
    outcome = adapter.device_reset(SystemResetAuthorization(True, True))
    release = threading.Event()
    started = threading.Event()
    finished = threading.Event()
    original = discovery._load_hid

    def blocked_binding():
        started.set()
        try:
            release.wait(2)
            return original()
        finally:
            finished.set()

    monkeypatch.setattr(discovery, "_load_hid", blocked_binding)
    start = time.monotonic()
    try:
        with pytest.raises(TransportError, match="not confirmed"):
            adapter.wait_for_device_reset(outcome, timeout=0.1)
        assert started.is_set()
        assert time.monotonic() - start < 0.6
    finally:
        release.set()
        assert finished.wait(2)


def test_system_reset_recovery_rejects_adapter_opened_after_deadline(monkeypatch):
    install_fake_hid(monkeypatch)
    adapter = open_adapter()
    outcome = adapter.device_reset(SystemResetAuthorization(True, True))
    original = discovery._load_hid
    calls = 0

    def slow_open_binding():
        nonlocal calls
        calls += 1
        if calls == 2:
            time.sleep(0.15)
        return original()

    monkeypatch.setattr(discovery, "_load_hid", slow_open_binding)
    with pytest.raises(TransportError, match="not confirmed") as caught:
        adapter.wait_for_device_reset(outcome, timeout=0.05)

    caught.value.completion.result(timeout=2)


@pytest.mark.parametrize(
    "blocked_stage", ["old_close", "candidate_open", "device_factory", "candidate_close"]
)
def test_system_reset_recovery_deadline_retains_late_cleanup(monkeypatch, blocked_stage):
    module = install_fake_hid(monkeypatch)
    adapter = open_adapter()
    outcome = adapter.device_reset(SystemResetAuthorization(True, True))
    entered = threading.Event()
    release = threading.Event()
    closes = []
    close = module.handle.close

    def tracked_close():
        closes.append(True)
        if (blocked_stage == "old_close" and len(closes) == 1) or (
            blocked_stage == "candidate_close" and len(closes) == 2
        ):
            entered.set()
            release.wait(5)
        close()

    monkeypatch.setattr(module.handle, "close", tracked_close)
    if blocked_stage == "candidate_open":
        open_path = module.handle.open_path

        def blocked_open_path(path):
            entered.set()
            release.wait(5)
            open_path(path)

        monkeypatch.setattr(module.handle, "open_path", blocked_open_path)
    elif blocked_stage == "device_factory":
        new_device = module.device

        def blocked_device():
            entered.set()
            release.wait(5)
            return new_device()

        monkeypatch.setattr(module, "device", blocked_device)
    elif blocked_stage == "candidate_close":
        identity = bytearray(module.handle.features[0x01])
        identity[8:16] = b"OTHER\0\0\0"
        module.handle.features[0x01] = bytes(identity)

    started = time.monotonic()
    try:
        with pytest.raises(SystemResetRecoveryTimeout, match="not confirmed") as caught:
            adapter.wait_for_device_reset(outcome, timeout=0.1)
        assert entered.is_set()
        assert time.monotonic() - started < 0.6
        assert not caught.value.completion.done()
        assert not caught.value.completion.cancel()
        with pytest.raises(UnsupportedOperationError, match="already in progress"):
            adapter.wait_for_device_reset(outcome, timeout=0.1)
    finally:
        release.set()
    caught.value.completion.result(timeout=2)
    assert len(closes) == (1 if blocked_stage == "old_close" else 2)


def test_system_reset_recovery_reports_late_cleanup_failure(monkeypatch, caplog):
    module = install_fake_hid(monkeypatch)
    adapter = open_adapter()
    outcome = adapter.device_reset(SystemResetAuthorization(True, True))
    identity = bytearray(module.handle.features[0x01])
    identity[8:16] = b"OTHER\0\0\0"
    module.handle.features[0x01] = bytes(identity)
    entered = threading.Event()
    release = threading.Event()
    close = module.handle.close
    closes = 0

    def failed_candidate_close():
        nonlocal closes
        closes += 1
        if closes == 2:
            entered.set()
            release.wait(5)
            raise OSError("late close failed")
        close()

    monkeypatch.setattr(module.handle, "close", failed_candidate_close)
    try:
        with pytest.raises(TransportError, match="not confirmed") as caught:
            adapter.wait_for_device_reset(outcome, timeout=0.1)
        assert entered.is_set()
    finally:
        release.set()
    with pytest.raises(TransportError, match="failed to close") as late:
        caught.value.completion.result(timeout=2)
    assert "late close failed" in str(late.value.__cause__)
    assert "Late System Reset recovery or cleanup failed" in caplog.text


def test_system_reset_recovery_retains_failed_late_open_cleanup(monkeypatch):
    module = install_fake_hid(monkeypatch)
    adapter = open_adapter()
    outcome = adapter.device_reset(SystemResetAuthorization(True, True))
    entered = threading.Event()
    release = threading.Event()
    close = module.handle.close
    open_path = module.handle.open_path
    closes = 0

    def blocked_open(path):
        entered.set()
        release.wait(5)
        open_path(path)

    def failed_late_close():
        nonlocal closes
        closes += 1
        if closes == 2:
            raise OSError("late open cleanup failed")
        close()

    monkeypatch.setattr(module.handle, "open_path", blocked_open)
    monkeypatch.setattr(module.handle, "close", failed_late_close)
    try:
        with pytest.raises(SystemResetRecoveryTimeout) as caught:
            adapter.wait_for_device_reset(outcome, timeout=0.1)
        assert entered.is_set()
    finally:
        release.set()
    with pytest.raises(TransportError, match="rediscovery cleanup failed") as late:
        caught.value.completion.result(timeout=2)
    assert len(late.value.cleanup_errors) == 1
    assert "late open cleanup failed" in str(late.value.cleanup_errors[0].__cause__)


def test_system_reset_recovery_reports_late_device_factory_failure(monkeypatch):
    module = install_fake_hid(monkeypatch)
    adapter = open_adapter()
    outcome = adapter.device_reset(SystemResetAuthorization(True, True))
    entered = threading.Event()
    release = threading.Event()

    def create():
        entered.set()
        release.wait(5)
        raise OSError("late factory failure")

    monkeypatch.setattr(module, "device", create)
    try:
        with pytest.raises(SystemResetRecoveryTimeout) as caught:
            adapter.wait_for_device_reset(outcome, timeout=0.1)
        assert entered.is_set()
    finally:
        release.set()
    with pytest.raises(TransportError, match="rediscovery.*failed") as late:
        caught.value.completion.result(timeout=2)
    errors = late.value.cleanup_errors
    if errors:
        assert any("late factory failure" in str(error) for error in errors)
    else:
        assert "late factory failure" in str(late.value.__cause__)


@pytest.mark.parametrize("fail_late", [False, True])
def test_system_reset_recovery_retains_late_candidate_enumeration(monkeypatch, fail_late):
    module = install_fake_hid(monkeypatch)
    adapter = open_adapter()
    outcome = adapter.device_reset(SystemResetAuthorization(True, True))
    enumerate_devices = module.enumerate
    entered = threading.Event()
    release = threading.Event()
    calls = 0

    def blocked_enumerate(*args):
        nonlocal calls
        calls += 1
        if calls == 2:
            entered.set()
            release.wait(5)
            if fail_late:
                raise OSError("late enumeration failed")
        return enumerate_devices(*args)

    monkeypatch.setattr(module, "enumerate", blocked_enumerate)
    try:
        with pytest.raises(SystemResetRecoveryTimeout) as caught:
            adapter.wait_for_device_reset(outcome, timeout=0.1)
        assert entered.is_set()
        assert not caught.value.completion.done()
    finally:
        release.set()
    if fail_late:
        with pytest.raises(TransportError, match="rediscovery cleanup failed") as late:
            caught.value.completion.result(timeout=2)
        assert "late enumeration failed" in str(late.value.cleanup_errors[0])
    else:
        caught.value.completion.result(timeout=2)


def test_system_reset_recovery_default_deadline_is_five_seconds(monkeypatch):
    module = install_fake_hid(monkeypatch)
    adapter = open_adapter()
    outcome = adapter.device_reset(SystemResetAuthorization(True, True))
    entered = threading.Event()
    release = threading.Event()
    close = module.handle.close

    def blocked_close():
        entered.set()
        release.wait(8)
        close()

    monkeypatch.setattr(module.handle, "close", blocked_close)
    started = time.monotonic()
    try:
        with pytest.raises(SystemResetRecoveryTimeout) as caught:
            adapter.wait_for_device_reset(outcome)
        assert entered.is_set()
        assert 4.5 <= time.monotonic() - started < 7
        assert not caught.value.completion.done()
    finally:
        release.set()
    caught.value.completion.result(timeout=2)


@pytest.mark.parametrize("blocked_stage", ["factory", "open_path"])
def test_system_reset_recovery_cleans_up_late_opened_handle(monkeypatch, blocked_stage):
    module = install_fake_hid(monkeypatch)
    entered = threading.Event()
    release = threading.Event()
    created = []
    calls = 0

    def device_factory():
        nonlocal calls
        calls += 1
        if calls == 2 and blocked_stage == "factory":
            entered.set()
            release.wait(5)
        device = FakeHidDevice()
        if calls == 2 and blocked_stage == "open_path":
            open_path = device.open_path

            def blocked_open_path(path):
                entered.set()
                release.wait(5)
                open_path(path)

            device.open_path = blocked_open_path
        created.append(device)
        return device

    monkeypatch.setattr(module, "device", device_factory)
    adapter = open_adapter()
    outcome = adapter.device_reset(SystemResetAuthorization(True, True))
    try:
        with pytest.raises(TransportError, match="not confirmed") as caught:
            adapter.wait_for_device_reset(outcome, timeout=0.1)
        assert entered.is_set()
        assert not caught.value.completion.done()
    finally:
        release.set()
    caught.value.completion.result(timeout=2)
    assert len(created) == 2
    assert all(device.closed for device in created)


def test_interrupted_recovery_wait_closes_unclaimed_adapter(monkeypatch):
    install_fake_hid(monkeypatch)
    adapter = open_adapter()
    outcome = adapter.device_reset(SystemResetAuthorization(True, True))
    release = threading.Event()
    closed = threading.Event()

    class ReturningAdapter:
        def close(self):
            closed.set()

    def recover(self, outcome, deadline, record_failure):
        release.wait(2)
        return ReturningAdapter()

    monkeypatch.setattr(HidAdapter, "_recover_after_system_reset", recover)
    recovery = facade._ResetRecovery(adapter, outcome, time.monotonic() + 1)
    condition = recovery._operation._condition
    condition_wait = condition.wait
    waiter = threading.current_thread()

    def interrupted_wait(timeout=None):
        if threading.current_thread() is not waiter:
            return condition_wait(timeout)
        release.set()
        condition_wait(timeout)
        raise KeyboardInterrupt()

    monkeypatch.setattr(condition, "wait", interrupted_wait)
    with pytest.raises(KeyboardInterrupt):
        recovery.wait()
    recovery.completion.result(timeout=2)
    assert closed.is_set()
    adapter.close()


def test_bus_open_rejects_nonworking_suspend_inclusive_clock(monkeypatch):
    module = install_fake_hid(monkeypatch)

    def unavailable(_clock):
        raise ValueError("clock unavailable")

    monkeypatch.setattr(
        connection, "time", SimpleNamespace(CLOCK_BOOTTIME=7, clock_gettime=unavailable)
    )
    with pytest.raises(UnsupportedOperationError, match="suspend-inclusive"):
        open_adapter(bus_io=True)
    assert module.opened == []


def test_bus_open_rejects_missing_clock_gettime(monkeypatch):
    module = install_fake_hid(monkeypatch)
    monkeypatch.setattr(connection, "time", SimpleNamespace(CLOCK_BOOTTIME=7))
    with pytest.raises(UnsupportedOperationError, match="suspend-inclusive"):
        open_adapter(bus_io=True)
    assert module.opened == []


@pytest.mark.parametrize(
    ("platform", "clock_name"),
    [
        ("linux", "CLOCK_BOOTTIME"),
        ("darwin", "CLOCK_MONOTONIC_RAW"),
    ],
)
def test_bus_deadline_clock_uses_platform_sleep_inclusive_clock(monkeypatch, platform, clock_name):
    from openhidbus import backend as connection

    calls = []
    clock = SimpleNamespace(
        CLOCK_BOOTTIME=7,
        CLOCK_MONOTONIC_RAW=8,
        clock_gettime=lambda clock_id: calls.append(clock_id) or 42.5,
    )
    monkeypatch.setattr(connection, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(connection, "time", clock)
    assert connection.HidApiBackend._boottime() == 42.5
    assert calls == [getattr(clock, clock_name)]


@pytest.mark.parametrize(
    "monotonic_implementation",
    [
        "GetTickCount64()",
        "QueryPerformanceCounter()",
    ],
)
def test_windows_deadline_clock_uses_query_performance_counter(
    monkeypatch, monotonic_implementation
):
    from openhidbus import backend as connection

    def clock_info(name):
        return SimpleNamespace(
            implementation=(
                "QueryPerformanceCounter()" if name == "perf_counter" else monotonic_implementation
            ),
            monotonic=True,
            adjustable=False,
        )

    monkeypatch.setattr(connection, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(
        connection,
        "time",
        SimpleNamespace(
            get_clock_info=clock_info,
            monotonic=lambda: 1.0,
            perf_counter=lambda: 42.5,
        ),
    )
    assert connection.HidApiBackend._boottime() == 42.5


def test_windows_deadline_clock_rejects_unverified_clock(monkeypatch):
    from openhidbus import backend as connection

    monkeypatch.setattr(connection, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(
        connection,
        "time",
        SimpleNamespace(
            get_clock_info=lambda name: SimpleNamespace(
                implementation="unknown", monotonic=True, adjustable=False
            ),
            perf_counter=lambda: 42.5,
        ),
    )
    with pytest.raises(UnsupportedOperationError, match="suspend-inclusive"):
        connection.HidApiBackend._boottime()


def test_macos_deadline_clock_rejects_missing_raw_clock(monkeypatch):
    from openhidbus import backend as connection

    monkeypatch.setattr(connection, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(connection, "time", SimpleNamespace(clock_gettime=lambda _: 1.0))
    with pytest.raises(UnsupportedOperationError, match="suspend-inclusive"):
        connection.HidApiBackend._boottime()


def test_windows_deadline_clock_surfaces_clock_read_failure(monkeypatch):
    from openhidbus import backend as connection

    def unavailable():
        raise OSError("clock unavailable")

    monkeypatch.setattr(connection, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(
        connection,
        "time",
        SimpleNamespace(
            get_clock_info=lambda _: SimpleNamespace(
                implementation="QueryPerformanceCounter()", monotonic=True, adjustable=False
            ),
            perf_counter=unavailable,
        ),
    )
    with pytest.raises(UnsupportedOperationError, match="suspend-inclusive") as caught:
        connection.HidApiBackend._boottime()
    assert isinstance(caught.value.__cause__, OSError)


def test_native_deadline_clock_advances():
    from openhidbus.backend import HidApiBackend

    if sys.platform not in ("linux", "win32", "darwin"):
        pytest.skip("platform has no configured deadline clock")
    start = HidApiBackend._boottime()
    time.sleep(0.01)
    assert HidApiBackend._boottime() > start


@pytest.mark.parametrize("allowance", [True, 0, 1000, -1, 1.5, 0x1_0000_0000])
def test_invalid_total_wait_allowance_is_rejected_before_open(monkeypatch, allowance):
    module = install_fake_hid(monkeypatch)
    with pytest.raises(ValueError, match="total_wait_allowance_ms"):
        open_adapter(bus_io=True, total_wait_allowance_ms=allowance)
    assert module.opened == []


def test_configured_total_wait_applies_to_bus_exchange(monkeypatch):
    from openhidbus.backend import HidApiBackend

    module = install_fake_hid(monkeypatch)
    ticks = iter((0.0, 0.0, 0.0, 2.0))
    monkeypatch.setattr(HidApiBackend, "_boottime", staticmethod(lambda: next(ticks)))
    with open_adapter(bus_io=True, total_wait_allowance_ms=1001) as adapter:
        channel = adapter._channel(0x21, 64, 100)
        with pytest.raises(CompletionUnknownError) as caught:
            channel.exchange(lambda seq: I2cClock(seq, 100_000))
    assert isinstance(caught.value.__cause__, TimeoutError)
    assert len(module.handle.output) == 1


@pytest.mark.parametrize("platform", ["linux", "win32", "darwin"])
def test_bus_open_and_exchange_using_hidapi_binding(monkeypatch, platform):
    module = install_fake_hid(monkeypatch)
    for module_under_test in (connection, discovery):
        monkeypatch.setattr(module_under_test, "sys", SimpleNamespace(platform=platform))

    def response(size, timeout):
        frame = module.handle.output[-1]
        request = StreamHeader.decode(frame[4 : 4 + frame[3]])
        message = StreamHeader(request.seq, 0x21, 0, 0, 0, 0).encode()
        return fragment_message(0x21, message + (100_000).to_bytes(4, "little"), 64)[0]

    monkeypatch.setattr(module.handle, "read", response, raising=False)
    with open_adapter(bus_io=True) as adapter:
        channel = adapter._channel(0x21, 64, 100)
        assert channel.exchange(lambda seq: I2cClock(seq, 100_000)) == (0, 100_000)
    assert len(module.handle.output) == 1
    assert module.handle.closed


def test_hid_only_bus_open_rejects_mismatched_report_declarations(monkeypatch):
    module = install_fake_hid(monkeypatch)
    for module_under_test in (connection, discovery):
        monkeypatch.setattr(module_under_test, "sys", SimpleNamespace(platform="linux"))
    descriptor = bytes(module.handle.get_report_descriptor())
    monkeypatch.setattr(
        module.handle,
        "get_report_descriptor",
        lambda: descriptor.replace(bytes.fromhex("85 40 09 06"), bytes.fromhex("85 40 09 05")),
    )
    with pytest.raises(TransportError, match="declaration"):
        open_adapter(bus_io=True)
    assert module.handle.output == []
    assert module.handle.closed


@pytest.mark.parametrize("mismatches, succeeds", [(1, True), (3, False)])
def test_discovery_restarts_a_bounded_number_of_times_on_session_change(
    monkeypatch, mismatches, succeeds
):
    module = install_fake_hid(monkeypatch)
    complete = connection.HidApiBackend.complete_discovery
    attempts = 0

    def finish_discovery(backend, **kwargs):
        nonlocal attempts
        if attempts < mismatches:
            attempts += 1
            raise SessionMismatchError("session changed during discovery")
        complete(backend, **kwargs)

    monkeypatch.setattr(connection.HidApiBackend, "complete_discovery", finish_discovery)
    if succeeds:
        with open_adapter() as adapter:
            assert adapter.identity.session_id == 42
    else:
        with pytest.raises(SessionMismatchError):
            open_adapter()
    assert len(module.opened) == mismatches + int(succeeds)
    assert module.handle.output == []


def test_discovery_rejects_late_final_ready_without_admitting_output(monkeypatch):
    module = install_fake_hid(monkeypatch)
    original = module.handle.get_feature_report
    now = 0.0
    reads = []
    for module_under_test in (connection, discovery, native):
        monkeypatch.setattr(module_under_test, "monotonic", lambda: now)

    def read(report_id, length):
        nonlocal now
        reads.append(report_id)
        if report_id == 0x02:
            now = connection._DISCOVERY_TIMEOUT_S
        return original(report_id, length)

    monkeypatch.setattr(module.handle, "get_feature_report", read)
    with pytest.raises(TransportError, match="discovery deadline expired"):
        open_adapter(bus_io=True)
    assert reads == [0x01, 0x02]
    assert module.handle.closed
    assert not module.handle.output


def test_rediscovery_does_not_renew_elapsed_budget(monkeypatch):
    module = install_fake_hid(monkeypatch)
    original = module.handle.get_feature_report
    now = 0.0
    reads = []
    for module_under_test in (connection, discovery, native):
        monkeypatch.setattr(module_under_test, "monotonic", lambda: now)

    def read(report_id, length):
        nonlocal now
        reads.append(report_id)
        report = bytearray(original(report_id, length))
        if report_id == 0x02:
            now = connection._DISCOVERY_TIMEOUT_S - 1
        elif report_id == 0x01 and len(module.opened) == 2:
            now += 1
        return report

    monkeypatch.setattr(module.handle, "get_feature_report", read)
    complete = connection.HidApiBackend.complete_discovery

    def finish_discovery(backend, **kwargs):
        complete(backend, **kwargs)
        if len(module.opened) == 1:
            raise SessionMismatchError("session changed during discovery")

    monkeypatch.setattr(connection.HidApiBackend, "complete_discovery", finish_discovery)
    with pytest.raises(TransportError, match="discovery deadline expired"):
        open_adapter(bus_io=True)
    assert reads == [0x01, 0x02, 0x01]
    assert len(module.opened) == 2
    assert module.handle.closed
    assert not module.handle.output


def test_info_lookup_rejects_bool_and_negative_channel(monkeypatch):
    install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        with pytest.raises(ValueError, match="invalid I2C channel"):
            read_i2c_info(adapter, True)
        with pytest.raises(ValueError, match="invalid SPI channel"):
            read_spi_info(adapter, -1)


def test_i2c_bus_io_requires_explicit_bus_session(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with (
        open_adapter() as adapter,
        pytest.raises(UnsupportedOperationError, match="bus_io=True"),
    ):
        open_i2c_channel(adapter, 0, rate_hz=100_000)
    assert module.handle.output == []


def test_spi_bus_io_requires_explicit_bus_session(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with (
        open_adapter() as adapter,
        pytest.raises(UnsupportedOperationError, match="bus_io=True"),
    ):
        open_spi_channel(adapter, 0, 0, no_external_selects=True)
    assert module.handle.output == []


def test_no_bus_output_is_sent_before_safe_session_is_established(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        with pytest.raises(UnsupportedOperationError):
            open_i2c_channel(adapter, 0, rate_hz=100_000)
        with pytest.raises(UnsupportedOperationError):
            open_spi_channel(adapter, 0, 0, no_external_selects=True)
    assert module.handle.output == []


def test_safe_backend_starts_with_first_nonzero_sequence(monkeypatch):
    module = install_fake_hid(monkeypatch)

    def response(size, timeout):
        frame = module.handle.output[-1]
        request = StreamHeader.decode(frame[4 : 4 + frame[3]])
        message = StreamHeader(request.seq, 0x21, 0, 0, 0, 0).encode()
        return fragment_message(0x21, message + (100_000).to_bytes(4, "little"), 64)[0]

    monkeypatch.setattr(module.handle, "read", response, raising=False)
    with open_adapter(bus_io=True) as adapter:
        channel = adapter._channel(0x21, 64, 100)
        assert channel.exchange(lambda seq: I2cClock(seq, 100_000)) == (0, 100_000)
        frame = module.handle.output[-1]
    assert StreamHeader.decode(frame[4 : 4 + frame[3]]).seq == 1


@pytest.mark.parametrize(
    ("ordering", "clean_boundary", "message"),
    [
        (False, True, "Input with actual Output initiation"),
        (True, False, "clean host-traffic boundary"),
    ],
)
def test_bus_session_fails_closed_without_backend_safety(
    monkeypatch, ordering, clean_boundary, message
):
    module = install_fake_hid(monkeypatch)
    module.handle.supports_output_input_initiation_ordering = ordering
    module.handle.supports_clean_traffic_boundary = clean_boundary

    with pytest.raises(UnsupportedOperationError, match=message):
        open_adapter(bus_io=True)

    assert module.handle.output == []


def test_bus_discovery_validates_descriptor_and_reads_reset_status_last(monkeypatch):
    module = install_fake_hid(monkeypatch)
    calls = []
    original_descriptor = module.handle.get_report_descriptor
    original_feature = module.handle.get_feature_report

    def descriptor():
        calls.append("descriptor")
        return original_descriptor()

    def feature(report_id, length):
        calls.append(report_id)
        return original_feature(report_id, length)

    monkeypatch.setattr(module.handle, "get_report_descriptor", descriptor)
    monkeypatch.setattr(module.handle, "get_feature_report", feature)
    with open_adapter(bus_io=True):
        pass
    assert calls == ["descriptor", 0x01, 0x02]
    assert module.handle.output == []


@pytest.mark.parametrize("failure", ["missing", "malformed", "wrong-layout"])
def test_bus_discovery_refuses_unverified_report_layout(monkeypatch, failure):
    module = install_fake_hid(monkeypatch)
    descriptor = bytes(module.handle.get_report_descriptor())
    if failure == "missing":

        def unavailable():
            raise OSError("descriptor unavailable")

        monkeypatch.setattr(module.handle, "get_report_descriptor", unavailable)
    elif failure == "malformed":
        monkeypatch.setattr(module.handle, "get_report_descriptor", lambda: descriptor[:-1])
    else:
        monkeypatch.setattr(
            module.handle,
            "get_report_descriptor",
            lambda: descriptor.replace(bytes.fromhex("85 40 09 06"), bytes.fromhex("85 40 09 05")),
        )
    with pytest.raises(TransportError, match="descriptor|declaration") as info:
        open_adapter(bus_io=True)
    # Only a descriptor the adapter returned is reported as malformed.
    invalid = getattr(info.value, "_ohbp_invalid_adapter_report", False)
    assert invalid == (failure != "missing")
    assert module.handle.closed
    assert module.handle.output == []


@pytest.mark.parametrize("report_id", [0x01, 0x02])
def test_discovery_reports_malformed_identity_or_status_as_transport_error(monkeypatch, report_id):
    module = install_fake_hid(monkeypatch)
    report = bytearray(module.handle.features[report_id])
    report[1 if report_id == 0x01 else 2] ^= 0xFF
    module.handle.features[report_id] = bytes(report)
    with pytest.raises(TransportError, match="Identity|System Reset") as info:
        open_adapter()
    assert info.value._ohbp_invalid_adapter_report
    assert module.handle.closed


def test_invalid_info_channel_is_not_admitted_for_raw_output(monkeypatch):
    module = install_fake_hid(monkeypatch)
    report = bytearray(module.handle.features[0x20])
    report[1] = 0xFF
    module.handle.features[0x20] = bytes(report)
    with open_adapter(bus_io=True) as adapter:
        with pytest.raises(ValueError, match="invalid I2C INFO"):
            adapter._send_i2c_channel(0, StreamHeader(1, 0x20, 0, 0, 0, 0).encode())
        assert adapter.get_i2c_info(1).channel == 1
    assert module.handle.output == []


def test_missing_hidapi_has_an_installation_hint(monkeypatch):
    monkeypatch.setitem(sys.modules, "hid", None)
    monkeypatch.setitem(sys.modules, "hidraw", None)
    with pytest.raises(UnsupportedOperationError, match="check openhidbus installation"):
        open_adapter()


def test_close_failure_does_not_mask_active_exception(monkeypatch):
    module = install_fake_hid(monkeypatch)
    adapter = open_adapter()
    failure = ValueError("primary failure")
    cleanup = OSError("close failed")

    def fail_close():
        raise cleanup

    monkeypatch.setattr(module.handle, "close", fail_close)
    with pytest.raises(ValueError) as caught, adapter:
        raise failure
    assert caught.value is failure
    (close_error,) = caught.value.cleanup_errors
    assert isinstance(close_error, TransportError)
    assert close_error.__cause__ is cleanup


def test_close_failure_without_primary_error_is_raised(monkeypatch):
    module = install_fake_hid(monkeypatch)
    adapter = open_adapter()
    failure = OSError("close failed")

    def fail_close():
        raise failure

    monkeypatch.setattr(module.handle, "close", fail_close)
    with pytest.raises(TransportError, match="close") as caught, adapter:
        pass
    assert caught.value.__cause__ is failure


def test_closed_adapter_does_not_read_feature_reports(monkeypatch):
    module = install_fake_hid(monkeypatch)
    adapter = open_adapter()
    adapter.close()
    with pytest.raises(TransportError, match="closed"):
        adapter.feature_report(0x01)
    assert module.handle.output == []


def test_cleanup_failure_during_discovery_preserves_primary_error(monkeypatch):
    module = install_fake_hid(monkeypatch)
    failure = OSError("read failed")
    cleanup = OSError("close failed")

    def fail_read(*args):
        raise failure

    def fail_close():
        raise cleanup

    monkeypatch.setattr(module.handle, "get_feature_report", fail_read)
    monkeypatch.setattr(module.handle, "close", fail_close)
    with pytest.raises(TransportError, match="Feature report 0x01") as caught:
        open_adapter()
    assert caught.value.__cause__ is failure
    (close_error,) = caught.value.cleanup_errors
    assert isinstance(close_error, TransportError)
    assert close_error.__cause__ is cleanup


@pytest.mark.parametrize("method", ["open_path", "get_feature_report"])
def test_interrupted_open_or_discovery_closes_device(monkeypatch, method):
    module = install_fake_hid(monkeypatch)
    failure = KeyboardInterrupt()

    def interrupt(*args):
        raise failure

    monkeypatch.setattr(module.handle, method, interrupt)
    with pytest.raises(KeyboardInterrupt) as caught:
        open_adapter()
    assert caught.value is failure
    assert module.handle.closed


def test_interrupted_discovery_preserves_close_failure(monkeypatch):
    module = install_fake_hid(monkeypatch)
    failure = KeyboardInterrupt()
    cleanup = OSError("close failed")

    def interrupt(*args):
        raise failure

    def fail_close():
        raise cleanup

    monkeypatch.setattr(module.handle, "get_feature_report", interrupt)
    monkeypatch.setattr(module.handle, "close", fail_close)
    with pytest.raises(KeyboardInterrupt) as caught:
        open_adapter()
    assert caught.value is failure
    (close_error,) = caught.value.cleanup_errors
    assert isinstance(close_error, TransportError)
    assert close_error.__cause__ is cleanup


def test_smbus_bus_number_opens_the_only_adapter(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with SMBus(0) as bus:
        assert bus.funcs
        assert not module.handle.closed
    assert module.handle.closed
    assert module.handle.output == []


def test_spidev_bus_and_client_open_the_only_adapter(monkeypatch):
    module = install_fake_hid(monkeypatch)
    info = read_spi_info_from_features(module.handle)
    spi = SpiDev()
    spi.open_path("/dev/spidev0.0")
    with spi:
        assert spi.cshigh is bool(info.capabilities.cs_high & 1)
    assert module.handle.closed
    assert module.handle.output == []
    module.handle.closed = False
    with SpiDev(0, 0):
        pass
    assert module.handle.closed


def test_compatibility_facades_select_first_or_explicit_adapter(monkeypatch):
    module = install_fake_hid(monkeypatch, paths=(b"hid-path-0", b"hid-path-1"))
    with SMBus(0):
        assert module.handle.path == b"hid-path-0"
    module.handle.closed = False
    with SpiDev(0, 0):
        assert module.handle.path == b"hid-path-0"
    selector = discover_adapters()[1]
    with SMBus(0, adapter=selector):
        assert module.handle.path == b"hid-path-1"
    assert module.handle.closed


def test_compatibility_facades_leave_a_supplied_adapter_open(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter(bus_io=True) as adapter:
        with SMBus(0, adapter=adapter), SpiDev(0, 0, adapter=adapter):
            pass
        assert not module.handle.closed
        with pytest.raises(FileNotFoundError, match="not advertised"):
            SMBus(5, adapter=adapter)
        assert not module.handle.closed
    assert module.handle.closed


def test_smbus_unknown_channel_closes_the_adapter_it_opened(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with pytest.raises(FileNotFoundError, match="not advertised") as caught:
        SMBus(5)
    assert caught.value.errno == errno.ENOENT
    assert module.handle.closed
    assert module.handle.output == []


def test_compatibility_facades_share_one_session_per_adapter(monkeypatch):
    module = install_fake_hid(monkeypatch)
    bus = SMBus(0)
    spi = SpiDev(0, 0)
    assert len(module.opened) == 1
    bus.close()
    assert not module.handle.closed
    spi.close()
    assert module.handle.closed
    with SMBus(0):
        assert len(module.opened) == 2


def test_dropped_compatibility_facade_releases_the_shared_session(monkeypatch):
    module = install_fake_hid(monkeypatch)
    bus = SMBus(0)
    spi = SpiDev(0, 0)
    del bus
    gc.collect()
    assert not module.handle.closed
    del spi
    gc.collect()
    assert module.handle.closed


def test_replacing_an_externally_closed_shared_adapter_keeps_counts(monkeypatch):
    module = install_fake_hid(monkeypatch)
    bus = SMBus(0)
    bus._adapter.close()
    spi = SpiDev(0, 0)
    assert len(module.opened) == 2
    bus.close()
    assert [entry.holders for entry in facade._shared.values()] == [1]
    spi.close()
    assert facade._shared == {}
    assert module.handle.closed


def test_finalizer_bounds_the_shared_session_close(monkeypatch):
    install_fake_hid(monkeypatch)
    waits = []
    real_close = facade.HidAdapter.close

    def close(self, *, native_wait_timeout=None):
        waits.append(native_wait_timeout)
        real_close(self, native_wait_timeout=native_wait_timeout)

    monkeypatch.setattr(facade.HidAdapter, "close", close)
    bus = SMBus(0)
    del bus
    gc.collect()
    with SMBus(0):
        pass
    assert waits == [facade._FINALIZER_CLOSE_WAIT_S, None]


def test_compatibility_facades_left_open_at_exit_shut_down_cleanly():
    code = (
        "import pytest\n"
        "from tests.backend.fakes import install_fake_hid\n"
        "from openhidbus import SMBus, SpiDev\n"
        "install_fake_hid(pytest.MonkeyPatch())\n"
        "bus, spi = SMBus(0), SpiDev(0, 0)\n"
    )
    root = Path(__file__).resolve().parents[2]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join((str(root / "src"), str(root)))}
    result = subprocess.run(
        [sys.executable, "-W", "error", "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=root,
        env=env,
    )
    assert result.returncode == 0
    assert result.stderr == ""


def test_opening_one_shared_adapter_does_not_delay_another(monkeypatch):
    install_fake_hid(monkeypatch, paths=(b"hid-path-0", b"hid-path-1"))
    slow, fast = discover_adapters()
    entered, resume = threading.Event(), threading.Event()
    real_open = facade._open_adapter_with_deadline

    def open_adapter_slowly(selector, *args, **kwargs):
        if selector == slow:
            entered.set()
            assert resume.wait(5)
        return real_open(selector, *args, **kwargs)

    monkeypatch.setattr(facade, "_open_adapter_with_deadline", open_adapter_slowly)
    worker = threading.Thread(target=lambda: SMBus(0, adapter=slow).close())
    worker.start()
    try:
        assert entered.wait(5)
        with SMBus(0, adapter=fast):
            pass
    finally:
        resume.set()
        worker.join(5)
    assert not worker.is_alive()
    assert facade._shared == {}


def read_spi_info_from_features(handle):
    from openhidbus.ohbp.reports import DeviceIdentity
    from openhidbus.ohbp.spi_info import SpiInfo

    identity = DeviceIdentity.from_report(handle.features[0x01])
    return SpiInfo.from_report(identity, 0, handle.features[0x40])
