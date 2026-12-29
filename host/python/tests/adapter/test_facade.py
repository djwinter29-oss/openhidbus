# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Public HID adapter lifetime and fail-closed behavior."""

import sys
import time
from types import SimpleNamespace

import pytest

from openhidbus.adapter import HidAdapter, open_adapter
from openhidbus.codecs import StreamHeader, fragment_message
from openhidbus.errors import (
    CompletionUnknownError,
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
)
from openhidbus.i2c import open_i2c_channel, read_i2c_info
from openhidbus.i2c.commands import I2cClock
from openhidbus.session import channels, connection
from openhidbus.session.reset import SystemResetAuthorization
from openhidbus.spi import SpiSelectEvent, open_spi_channel, read_spi_info
from tests.backends.fakes import FakeHidDevice, install_fake_hid


def test_open_adapter_selects_single_hidapi_interface_and_decodes_identity(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        assert isinstance(adapter, HidAdapter)
        assert adapter.identity.session_id == 42
        assert adapter.identity.i2c_count == 2
        assert adapter.identity.spi_count == 1
        assert adapter.selector == "hid-path-0"
        assert module.handle.path == b"hid-path-0"
    assert module.handle.closed


def test_open_adapter_rejects_unadmitted_hidapi_version(monkeypatch):
    module = install_fake_hid(monkeypatch)
    module.__version__ = "0.14.0"

    with pytest.raises(UnsupportedOperationError, match="hidapi 0.15 or 0.16"):
        open_adapter()


def test_open_adapter_rejects_unprofiled_native_module(monkeypatch):
    module = install_fake_hid(monkeypatch)
    module.__file__ = "hid.pyd"

    with pytest.raises(UnsupportedOperationError, match="admitted version profile"):
        open_adapter()


@pytest.mark.parametrize("version, handle_count", [("0.15.0", 1), ("0.16.0", 2)])
def test_hidapi_uses_admitted_process_handles(monkeypatch, version, handle_count):
    from openhidbus.session import connection

    module = install_fake_hid(monkeypatch)
    module.__version__ = version
    devices = []

    def process_device():
        device = FakeHidDevice()
        devices.append(device)
        return device

    monkeypatch.setattr(connection, "ProcessHidDevice", process_device)
    with open_adapter():
        assert len(devices) == handle_count
        assert all(device.path == b"hid-path-0" for device in devices)
    assert all(device.closed for device in devices)


def test_hidapi_015_uses_nonblocking_reader_for_failure_diagnostics(monkeypatch):
    from openhidbus.session import connection

    module = install_fake_hid(monkeypatch)
    module.__version__ = "0.15.0"
    device = FakeHidDevice()
    diagnostic_reads = []

    def get_feature_report_if_idle(report_num, max_length):
        diagnostic_reads.append(report_num)
        return device.get_feature_report(report_num, max_length)

    device.get_feature_report_if_idle = get_feature_report_if_idle
    monkeypatch.setattr(connection, "ProcessHidDevice", lambda: device)

    with open_adapter() as adapter:
        assert adapter.diagnostic_feature_report(0x20)[0] == 0x20

    assert diagnostic_reads == [0x20]


@pytest.mark.skipif(sys.platform != "linux", reason="Linux hidraw backend")
def test_hidapi_015_bus_session_uses_independent_hidraw_diagnostics(monkeypatch):
    module = install_fake_hid(monkeypatch)
    module.__version__ = "0.15.0"
    reader = FakeHidDevice()
    reader_closed = []
    reader.close = lambda: reader_closed.append(True)
    opened_paths = []
    monkeypatch.setattr(connection, "ProcessHidDevice", lambda: module.handle)
    monkeypatch.setattr(
        connection,
        "LinuxHidrawFeatureReader",
        lambda path: opened_paths.append(path) or reader,
    )
    module.handle.get_feature_report_if_idle = lambda *_args: pytest.fail(
        "HIDAPI owner must not be used for independent diagnostics"
    )

    with open_adapter(unverified_bus_io=True) as adapter:
        assert adapter.diagnostic_feature_report(0x20)[0] == 0x20

    assert opened_paths == [b"hid-path-0"]
    assert reader_closed == [True]


@pytest.mark.skipif(sys.platform != "linux", reason="Linux hidraw backend")
def test_hidapi_015_hidraw_open_failure_closes_main_handle(monkeypatch):
    module = install_fake_hid(monkeypatch)
    module.__version__ = "0.15.0"
    monkeypatch.setattr(connection, "ProcessHidDevice", lambda: module.handle)

    def fail_open(_path):
        raise TransportError("hidraw mapping failed")

    monkeypatch.setattr(connection, "LinuxHidrawFeatureReader", fail_open)
    with pytest.raises(TransportError, match="hidraw mapping failed"):
        open_adapter(unverified_bus_io=True)

    assert module.handle.closed


def test_adapter_close_passes_native_wait_timeout(monkeypatch):
    install_fake_hid(monkeypatch)
    adapter = open_adapter()
    original_close = adapter._session.close
    calls = []

    def close(*, native_wait_timeout=None):
        calls.append(native_wait_timeout)
        original_close(native_wait_timeout=native_wait_timeout)

    monkeypatch.setattr(adapter._session, "close", close)
    adapter.close(native_wait_timeout=0.25)
    assert calls == [0.25]


def test_bus_open_requires_suspend_inclusive_clock(monkeypatch):
    from openhidbus.session import connection

    module = install_fake_hid(monkeypatch)
    monkeypatch.setattr(connection, "time", SimpleNamespace())
    with pytest.raises(UnsupportedOperationError, match="suspend-inclusive"):
        open_adapter(unverified_bus_io=True)
    assert module.opened == []
    with open_adapter() as adapter:
        assert adapter.identity.session_id == 42


def test_fake_adapter_does_not_depend_on_host_suspend_inclusive_clock(monkeypatch):
    monkeypatch.delattr(time, "CLOCK_BOOTTIME", raising=False)
    module = install_fake_hid(monkeypatch)
    with open_adapter(unverified_bus_io=True):
        assert module.opened == [module.handle]
    assert module.handle.closed


def test_adapter_system_reset_is_explicit_and_never_repeated(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        outcome = adapter.request_system_reset(
            SystemResetAuthorization(
                no_prior_reset_can_arrive=True,
                board_wide_reset_safe=True,
            )
        )
        assert outcome.accepted is True
        assert outcome.error is None
        assert module.handle.feature_output == [
            bytes((0x02, 0x01)) + bytes(62)
        ]
        with pytest.raises(UnsupportedOperationError, match="already owned"):
            adapter.request_system_reset(
                SystemResetAuthorization(True, True)
            )


def test_adapter_system_reset_requires_exclusive_board_evidence(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        with pytest.raises(UnsupportedOperationError, match="prior"):
            adapter.request_system_reset(
                SystemResetAuthorization(False, True)
            )
        with pytest.raises(UnsupportedOperationError, match="board-wide"):
            adapter.request_system_reset(
                SystemResetAuthorization(True, False)
            )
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
    with open_adapter(unverified_bus_io=True) as adapter:
        channel = open_spi_channel(
            adapter,
            0,
            0,
            external_select_coordinator=coordinator,
        )
        adapter.request_system_reset(SystemResetAuthorization(True, True))
        assert coordinator.events == [SpiSelectEvent.SYSTEM_RESET]
        channel.close()
    assert SpiSelectEvent.SESSION_CLOSE in coordinator.events


def test_system_reset_recovery_reopens_and_reidentifies(monkeypatch):
    install_fake_hid(monkeypatch)
    adapter = open_adapter()
    outcome = adapter.request_system_reset(SystemResetAuthorization(True, True))

    returned = adapter.wait_for_system_reset(outcome, timeout=0.25)

    assert returned.identity.session_id != adapter.identity.session_id
    assert returned.selector == adapter.selector
    returned.close()


def test_bus_open_rejects_nonworking_suspend_inclusive_clock(monkeypatch):
    from openhidbus.session import connection

    module = install_fake_hid(monkeypatch)

    def unavailable(_clock):
        raise ValueError("clock unavailable")

    monkeypatch.setattr(
        connection, "time", SimpleNamespace(CLOCK_BOOTTIME=7, clock_gettime=unavailable)
    )
    with pytest.raises(UnsupportedOperationError, match="suspend-inclusive"):
        open_adapter(unverified_bus_io=True)
    assert module.opened == []


def test_bus_open_rejects_missing_clock_gettime(monkeypatch):
    from openhidbus.session import connection

    module = install_fake_hid(monkeypatch)
    monkeypatch.setattr(connection, "time", SimpleNamespace(CLOCK_BOOTTIME=7))
    with pytest.raises(UnsupportedOperationError, match="suspend-inclusive"):
        open_adapter(unverified_bus_io=True)
    assert module.opened == []


@pytest.mark.parametrize(("platform", "clock_name"), [
    ("linux", "CLOCK_BOOTTIME"),
    ("darwin", "CLOCK_MONOTONIC_RAW"),
])
def test_bus_deadline_clock_uses_platform_sleep_inclusive_clock(monkeypatch, platform, clock_name):
    from openhidbus.session import connection

    calls = []
    clock = SimpleNamespace(
        CLOCK_BOOTTIME=7,
        CLOCK_MONOTONIC_RAW=8,
        clock_gettime=lambda clock_id: calls.append(clock_id) or 42.5,
    )
    monkeypatch.setattr(connection, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(connection, "time", clock)
    assert connection.HidSession._boottime() == 42.5
    assert calls == [getattr(clock, clock_name)]


@pytest.mark.parametrize("monotonic_implementation", [
    "GetTickCount64()",
    "QueryPerformanceCounter()",
])
def test_windows_deadline_clock_uses_query_performance_counter(monkeypatch, monotonic_implementation):
    from openhidbus.session import connection

    def clock_info(name):
        return SimpleNamespace(
            implementation=(
                "QueryPerformanceCounter()" if name == "perf_counter"
                else monotonic_implementation
            ),
            monotonic=True,
            adjustable=False,
        )

    monkeypatch.setattr(connection, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(
        connection, "time",
        SimpleNamespace(
            get_clock_info=clock_info,
            monotonic=lambda: 1.0,
            perf_counter=lambda: 42.5,
        ),
    )
    assert connection.HidSession._boottime() == 42.5


def test_windows_deadline_clock_rejects_unverified_clock(monkeypatch):
    from openhidbus.session import connection

    monkeypatch.setattr(connection, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(
        connection, "time",
        SimpleNamespace(
            get_clock_info=lambda name: SimpleNamespace(
                implementation="unknown", monotonic=True, adjustable=False
            ),
            perf_counter=lambda: 42.5,
        ),
    )
    with pytest.raises(UnsupportedOperationError, match="suspend-inclusive"):
        connection.HidSession._boottime()


def test_macos_deadline_clock_rejects_missing_raw_clock(monkeypatch):
    from openhidbus.session import connection

    monkeypatch.setattr(connection, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(connection, "time", SimpleNamespace(clock_gettime=lambda _: 1.0))
    with pytest.raises(UnsupportedOperationError, match="suspend-inclusive"):
        connection.HidSession._boottime()


def test_windows_deadline_clock_surfaces_clock_read_failure(monkeypatch):
    from openhidbus.session import connection

    def unavailable():
        raise OSError("clock unavailable")

    monkeypatch.setattr(connection, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(
        connection, "time",
        SimpleNamespace(
            get_clock_info=lambda _: SimpleNamespace(
                implementation="QueryPerformanceCounter()", monotonic=True, adjustable=False
            ),
            perf_counter=unavailable,
        ),
    )
    with pytest.raises(UnsupportedOperationError, match="suspend-inclusive") as caught:
        connection.HidSession._boottime()
    assert isinstance(caught.value.__cause__, OSError)


def test_native_deadline_clock_advances():
    from openhidbus.session.connection import HidSession

    if sys.platform not in ("linux", "win32", "darwin"):
        pytest.skip("platform has no configured deadline clock")
    start = HidSession._boottime()
    time.sleep(0.01)
    assert HidSession._boottime() > start


@pytest.mark.parametrize("allowance", [True, 0, 1000, -1, 1.5, 0x1_0000_0000])
def test_invalid_total_wait_allowance_is_rejected_before_open(monkeypatch, allowance):
    module = install_fake_hid(monkeypatch)
    with pytest.raises(ValueError, match="total_wait_allowance_ms"):
        open_adapter(unverified_bus_io=True, total_wait_allowance_ms=allowance)
    assert module.opened == []


def test_configured_total_wait_applies_to_bus_exchange(monkeypatch):
    from openhidbus.session.connection import HidSession

    module = install_fake_hid(monkeypatch)
    ticks = iter((0.0, 0.0, 0.0, 2.0))
    monkeypatch.setattr(HidSession, "_boottime", staticmethod(lambda: next(ticks)))
    with open_adapter(unverified_bus_io=True, total_wait_allowance_ms=1001) as adapter:
        channel = adapter._channel(0x21, 64, 100)
        with pytest.raises(CompletionUnknownError) as caught:
            channel.exchange(lambda seq: I2cClock(seq, 100_000))
    assert isinstance(caught.value.__cause__, TimeoutError)
    assert len(module.handle.output) == 1


def test_bus_open_refuses_missing_usb_interface_evidence(monkeypatch):
    from openhidbus.session import connection

    module = install_fake_hid(monkeypatch)
    def reject(_path):
        raise TransportError("USB endpoint evidence unavailable")

    monkeypatch.setattr(connection, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(connection, "validate_usb_interface", reject)
    with pytest.raises(TransportError, match="endpoint evidence unavailable"):
        open_adapter(unverified_bus_io=True)
    assert module.handle.output == []
    assert module.handle.closed


def test_bus_open_and_exchange_using_hid_only(monkeypatch):
    from openhidbus.session import connection

    module = install_fake_hid(monkeypatch)
    monkeypatch.setattr(connection, "sys", SimpleNamespace(platform="linux"))

    def response(size, timeout):
        frame = module.handle.output[-1]
        request = StreamHeader.decode(frame[4:4 + frame[3]])
        message = StreamHeader(request.seq, 0x21, 0, 0, 0, 0).encode()
        return fragment_message(0x21, message + (100_000).to_bytes(4, "little"), 64)[0]

    monkeypatch.setattr(module.handle, "read", response, raising=False)
    with open_adapter(unverified_bus_io=True) as adapter:
        channel = adapter._channel(0x21, 64, 100)
        assert channel.exchange(lambda seq: I2cClock(seq, 100_000)) == (0, 100_000)
    assert len(module.handle.output) == 1
    assert module.handle.closed


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_bus_open_rejects_unadmitted_platform(monkeypatch, platform):
    from openhidbus.session import connection

    module = install_fake_hid(monkeypatch)
    module.__version__ = "0.16.0"
    monkeypatch.setattr(connection, "sys", SimpleNamespace(platform=platform))
    devices = []

    def process_device():
        device = FakeHidDevice()
        devices.append(device)
        return device

    monkeypatch.setattr(connection, "ProcessHidDevice", process_device)
    with pytest.raises(UnsupportedOperationError, match="OS backend"):
        open_adapter(unverified_bus_io=True)
    assert all(not device.output for device in devices)
    assert all(device.closed for device in devices)


def test_hid_only_bus_open_rejects_mismatched_report_declarations(monkeypatch):
    from openhidbus.session import connection

    module = install_fake_hid(monkeypatch)
    monkeypatch.setattr(connection, "sys", SimpleNamespace(platform="linux"))
    descriptor = bytes(module.handle.get_report_descriptor())
    monkeypatch.setattr(
        module.handle, "get_report_descriptor",
        lambda: descriptor.replace(bytes.fromhex("85 40 09 06"), bytes.fromhex("85 40 09 05")),
    )
    with pytest.raises(TransportError, match="declaration"):
        open_adapter(unverified_bus_io=True)
    assert module.handle.output == []
    assert module.handle.closed


@pytest.mark.parametrize("mismatches, succeeds", [(1, True), (3, False)])
def test_discovery_restarts_a_bounded_number_of_times_on_session_change(
    monkeypatch, mismatches, succeeds
):
    module = install_fake_hid(monkeypatch)
    original = module.handle.get_feature_report
    attempts = 0

    def read(report_id, length):
        nonlocal attempts
        report = bytes(original(report_id, length))
        if report_id == 0x20 and attempts < mismatches:
            attempts += 1
            changed = bytearray(report)
            changed[4:6] = (43).to_bytes(2, "little")
            return changed
        return report

    module.handle.get_feature_report = read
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
    monkeypatch.setattr(connection, "monotonic", lambda: now)

    def read(report_id, length):
        nonlocal now
        reads.append(report_id)
        if report_id == 0x02:
            now = connection._DISCOVERY_TIMEOUT_S
        return original(report_id, length)

    monkeypatch.setattr(module.handle, "get_feature_report", read)
    with pytest.raises(TransportError, match="discovery deadline expired"):
        open_adapter(unverified_bus_io=True)
    assert reads == [0x01, 0x20, 0x22, 0x40, 0x02]
    assert module.handle.closed
    assert not module.handle.output


def test_rediscovery_does_not_renew_elapsed_budget(monkeypatch):
    module = install_fake_hid(monkeypatch)
    original = module.handle.get_feature_report
    now = 0.0
    reads = []
    monkeypatch.setattr(connection, "monotonic", lambda: now)

    def read(report_id, length):
        nonlocal now
        reads.append(report_id)
        report = bytearray(original(report_id, length))
        if report_id == 0x20:
            now = connection._DISCOVERY_TIMEOUT_S - 1
            report[4:6] = (43).to_bytes(2, "little")
        elif report_id == 0x01 and len(module.opened) == 2:
            now += 1
        return report

    monkeypatch.setattr(module.handle, "get_feature_report", read)
    with pytest.raises(TransportError, match="discovery deadline expired"):
        open_adapter(unverified_bus_io=True)
    assert reads == [0x01, 0x20, 0x01]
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


def test_i2c_bus_io_requires_explicit_unverified_session(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        with pytest.raises(
            UnsupportedOperationError, match="unverified_bus_io=True"
        ):
            open_i2c_channel(adapter, 0, rate_hz=100_000)
    assert module.handle.output == []


def test_spi_bus_io_requires_explicit_unverified_session(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        with pytest.raises(
            UnsupportedOperationError, match="unverified_bus_io=True"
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


def test_explicit_unverified_sessions_can_exchange_without_reset(monkeypatch):
    module = install_fake_hid(monkeypatch)
    seeds = iter((10, 20))
    monkeypatch.setattr(channels.secrets, "randbelow", lambda bound: next(seeds))

    def response(size, timeout):
        frame = module.handle.output[-1]
        request = StreamHeader.decode(frame[4:4 + frame[3]])
        message = StreamHeader(request.seq, 0x21, 0, 0, 0, 0).encode()
        return fragment_message(0x21, message + (100_000).to_bytes(4, "little"), 64)[0]

    monkeypatch.setattr(module.handle, "read", response, raising=False)
    sequences = []
    for _ in range(2):
        with open_adapter(unverified_bus_io=True) as adapter:
            channel = adapter._channel(0x21, 64, 100)
            assert channel.exchange(lambda seq: I2cClock(seq, 100_000)) == (0, 100_000)
            frame = module.handle.output[-1]
            sequences.append(StreamHeader.decode(frame[4:4 + frame[3]]).seq)
    assert sequences == [11, 21]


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
    with open_adapter(unverified_bus_io=True):
        pass
    assert calls == ["descriptor", 0x01, 0x20, 0x22, 0x40, 0x02]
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
            module.handle, "get_report_descriptor",
            lambda: descriptor.replace(bytes.fromhex("85 40 09 06"), bytes.fromhex("85 40 09 05")),
        )
    with pytest.raises(TransportError, match="descriptor|declaration"):
        open_adapter(unverified_bus_io=True)
    assert module.handle.closed
    assert module.handle.output == []


def test_invalid_info_channel_is_not_admitted_for_raw_output(monkeypatch):
    module = install_fake_hid(monkeypatch)
    report = bytearray(module.handle.features[0x20])
    report[1] = 0xFF
    module.handle.features[0x20] = bytes(report)
    with open_adapter(unverified_bus_io=True) as adapter:
        with pytest.raises(ValueError, match="not advertised"):
            adapter._channel(0x21, 64, 100)
        assert adapter._channel(0x23, 64, 100)
    assert module.handle.output == []


def test_unverified_bus_io_cannot_be_combined_with_usb_reset():
    with pytest.raises(ValueError, match="mutually exclusive"):
        open_adapter(reset_usb_on_start=True, unverified_bus_io=True)


def test_reset_request_is_refused_before_open_without_safety_assessment(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with pytest.raises(UnsupportedOperationError, match="SPI safety"):
        open_adapter(reset_usb_on_start=True)
    assert module.opened == []
    assert module.handle.output == []


def test_missing_hidapi_extra_has_an_install_hint(monkeypatch):
    monkeypatch.setitem(sys.modules, "hid", None)
    with pytest.raises(UnsupportedOperationError, match=r"openhidbus\[hid\]"):
        open_adapter()


def test_close_failure_does_not_mask_active_exception(monkeypatch):
    module = install_fake_hid(monkeypatch)
    adapter = open_adapter()
    failure = ValueError("primary failure")
    cleanup = OSError("close failed")

    def fail_close():
        raise cleanup

    monkeypatch.setattr(module.handle, "close", fail_close)
    with pytest.raises(ValueError) as caught:
        with adapter:
            raise failure
    assert caught.value is failure
    close_error, = caught.value.cleanup_errors
    assert isinstance(close_error, TransportError)
    assert close_error.__cause__ is cleanup


def test_close_failure_without_primary_error_is_raised(monkeypatch):
    module = install_fake_hid(monkeypatch)
    adapter = open_adapter()
    failure = OSError("close failed")

    def fail_close():
        raise failure

    monkeypatch.setattr(module.handle, "close", fail_close)
    with pytest.raises(TransportError, match="close") as caught:
        with adapter:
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
    close_error, = caught.value.cleanup_errors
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
    close_error, = caught.value.cleanup_errors
    assert isinstance(close_error, TransportError)
    assert close_error.__cause__ is cleanup
