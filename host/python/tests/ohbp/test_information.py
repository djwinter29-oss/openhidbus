# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Feature information through an opened OHBP adapter."""

from collections import deque
from threading import Event, Thread

import pytest

from openhidbus import SystemStatus, open_adapter
from openhidbus.errors import (
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
)
from openhidbus.ohbp._frame import fragment_message
from openhidbus.ohbp._stream import StreamHeader
from openhidbus.ohbp.i2c_channel import HidI2cChannel
from openhidbus.ohbp.spi_channel import HidSpiChannel, SpiSettings
from tests.backend.fakes import install_fake_hid


def test_adapter_open_and_status_do_not_read_channel_info(monkeypatch):
    module = install_fake_hid(monkeypatch)
    read = module.handle.get_feature_report
    reports = []

    def read_feature(report_id, size):
        reports.append(report_id)
        if report_id not in (0x01, 0x02):
            raise OSError("unused channel INFO is unavailable")
        return read(report_id, size)

    module.handle.get_feature_report = read_feature
    with open_adapter() as adapter:
        assert adapter.status.identity == adapter.identity
        assert adapter.status.system_status is SystemStatus.READY
        report = bytearray(module.handle.features[0x02])
        report[1] = 1
        module.handle.features[0x02] = bytes(report)
        assert adapter.status.system_status is SystemStatus.REBOOTING
    assert set(reports) == {0x01, 0x02}


def test_unavailable_unused_channel_does_not_prevent_other_info_reads(monkeypatch):
    module = install_fake_hid(monkeypatch)
    read = module.handle.get_feature_report

    def read_feature(report_id, size):
        if report_id == 0x20:
            raise OSError("I2C INFO unavailable")
        return read(report_id, size)

    module.handle.get_feature_report = read_feature
    with open_adapter() as adapter:
        assert adapter.get_spi_info(0).session_id == adapter.identity.session_id
        with pytest.raises(TransportError, match="0x20"):
            adapter.get_i2c_info(0)
        assert adapter.get_i2c_info(1).session_id == adapter.identity.session_id
        assert not module.handle.output


@pytest.mark.parametrize(
    ("report_id", "info_method"), [(0x20, "get_i2c_info"), (0x40, "get_spi_info")]
)
def test_bus_info_is_read_on_demand_not_from_an_adapter_cache(monkeypatch, report_id, info_method):
    module = install_fake_hid(monkeypatch)
    with open_adapter() as adapter:
        read_info = getattr(adapter, info_method)
        initial = read_info(0)
        changed = bytearray(module.handle.features[report_id])
        changed[8:12] = (400_000).to_bytes(4, "little")
        module.handle.features[report_id] = bytes(changed)
        assert read_info(0).clock_hz == 400_000
        assert initial.clock_hz != 400_000


def test_open_adapter_normalizes_63_byte_feature_reports(monkeypatch):
    module = install_fake_hid(monkeypatch)
    module.handle.feature_reports_without_id = True
    with open_adapter() as adapter:
        assert adapter.identity.session_id == 42
        assert adapter.get_i2c_info(0).session_id == 42
        assert adapter.get_spi_info(0).session_id == 42


def test_system_status_is_fresh_and_read_only_and_reboot_blocks_output(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter(bus_io=True) as adapter:
        i2c = HidI2cChannel(adapter, adapter.get_i2c_info(0), rate_hz=None)
        assert adapter._read_system_status() is SystemStatus.READY

        report = bytearray(module.handle.features[0x02])
        report[1] = 1
        report[2] = 1
        module.handle.features[0x02] = bytes(report)
        with pytest.raises(TransportError, match="invalid System Reset"):
            adapter._read_system_status()

        report[2] = 0
        module.handle.features[0x02] = bytes(report)
        assert adapter._read_system_status() is SystemStatus.REBOOTING
        report[1] = 0
        module.handle.features[0x02] = bytes(report)
        assert adapter._read_system_status() is SystemStatus.READY
        with pytest.raises(SessionMismatchError, match="rediscovery"):
            i2c.transfer(0x50, b"\x10", 0)
        assert not module.handle.output


def test_session_mismatch_fails_when_bus_info_is_decoded(monkeypatch):
    module = install_fake_hid(monkeypatch)
    i2c_info = bytearray(module.handle.features[0x20])
    i2c_info[4:6] = (43).to_bytes(2, "little")
    module.handle.features[0x20] = bytes(i2c_info)
    with pytest.raises(SessionMismatchError, match="session"), open_adapter() as adapter:
        adapter.get_i2c_info(0)
    assert module.handle.closed


def test_session_mismatch_and_close_failure_are_both_preserved(monkeypatch):
    module = install_fake_hid(monkeypatch)
    i2c_info = bytearray(module.handle.features[0x20])
    i2c_info[4:6] = (43).to_bytes(2, "little")
    module.handle.features[0x20] = bytes(i2c_info)
    cleanup = OSError("close failed")

    def fail_close():
        raise cleanup

    monkeypatch.setattr(module.handle, "close", fail_close)
    with (
        pytest.raises(SessionMismatchError, match="session") as caught,
        open_adapter() as adapter,
    ):
        adapter.get_i2c_info(0)
    (close_error,) = caught.value.cleanup_errors
    assert isinstance(close_error, TransportError)
    assert close_error.__cause__ is cleanup


@pytest.mark.parametrize("report_id", [0x20, 0x40])
def test_info_read_failure_is_not_silently_skipped(monkeypatch, report_id):
    module = install_fake_hid(monkeypatch)
    original = module.handle.get_feature_report

    def read(report_num, max_length):
        if report_num == report_id:
            raise OSError("device disconnected")
        return original(report_num, max_length)

    module.handle.get_feature_report = read
    with pytest.raises(TransportError, match=f"0x{report_id:02x}"), open_adapter() as adapter:
        (adapter.get_i2c_info if report_id == 0x20 else adapter.get_spi_info)(0)
    assert module.handle.closed
    assert module.handle.output == []


@pytest.mark.parametrize("report_id", [0x20, 0x40])
def test_invalid_info_fails_when_decoded(monkeypatch, report_id):
    module = install_fake_hid(monkeypatch)
    module.handle.features[report_id] = bytes([report_id]) + bytes(63)
    with open_adapter() as adapter:
        read_info = adapter.get_i2c_info if report_id == 0x20 else adapter.get_spi_info
        with pytest.raises(ValueError):
            read_info(0)


def test_malformed_info_report_fails_when_read(monkeypatch):
    module = install_fake_hid(monkeypatch)
    report = module.handle.features[0x20]
    module.handle.features[0x20] = bytes([0x21]) + report[1:]
    with open_adapter() as adapter, pytest.raises(TransportError, match="Feature report"):
        adapter.get_i2c_info(0)


@pytest.mark.parametrize(
    ("report_id", "info_method"),
    [(0x20, "get_i2c_info"), (0x40, "get_spi_info")],
)
def test_on_demand_info_recovers_after_invalid_report(monkeypatch, report_id, info_method):
    module = install_fake_hid(monkeypatch)
    original = module.handle.features[report_id]
    with open_adapter() as adapter:
        before = adapter.status
        invalid = bytearray(original)
        invalid[1] = 0xFF
        module.handle.features[report_id] = bytes(invalid)

        assert adapter._read_feature(report_id) == bytes(invalid)
        with pytest.raises(ValueError, match="invalid .* INFO"):
            getattr(adapter, info_method)(0)
        assert adapter.status == before

        module.handle.features[report_id] = original
        assert getattr(adapter, info_method)(0).session_id == adapter.identity.session_id
        assert module.handle.output == []


def test_normal_feature_calls_are_serialized_on_one_backend_handle(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter(bus_io=True) as adapter:
        original_read = module.handle.get_feature_report
        refresh_at_second_channel = Event()
        newer_observed = Event()
        errors = []

        def delayed_read(report_id, length):
            if report_id == 0x22:
                refresh_at_second_channel.set()
                assert newer_observed.wait(timeout=2)
            return original_read(report_id, length)

        monkeypatch.setattr(module.handle, "get_feature_report", delayed_read)

        def read_second_channel():
            try:
                adapter.get_i2c_info(1)
            except BaseException as exc:
                errors.append(exc)

        thread = Thread(target=read_second_channel)
        thread.start()
        try:
            assert refresh_at_second_channel.wait(timeout=2)
            report = bytearray(module.handle.features[0x20])
            report[8:12] = (400_000).to_bytes(4, "little")
            module.handle.features[0x20] = bytes(report)
            with pytest.raises(TransportError, match="still blocked"):
                adapter._read_feature(0x20)
        finally:
            newer_observed.set()
            thread.join(timeout=3)
        assert not thread.is_alive()
        assert not errors
        adapter._read_feature(0x20)
        assert adapter.get_i2c_info(0).clock_hz == 400_000


def test_channel_operation_waits_for_prior_info_observation(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter(bus_io=True) as adapter:
        info = adapter.get_i2c_info(0)
        original_read = module.handle.get_feature_report
        read_started, allow_read, operation_started = Event(), Event(), Event()
        errors = []

        def delayed_read(report_id, length):
            if report_id == 0x20:
                read_started.set()
                assert allow_read.wait(timeout=2)
            return original_read(report_id, length)

        monkeypatch.setattr(module.handle, "get_feature_report", delayed_read)
        second: Thread | None = None

        def read():
            try:
                adapter._read_feature(0x20)
            except BaseException as exc:
                errors.append(exc)

        def operate(channel):
            with channel.operation():
                operation_started.set()

        first = Thread(target=read)
        second = Thread(target=operate)
        first.start()
        try:
            assert read_started.wait(timeout=2)
            channel = adapter._channel(0x21, info.capabilities.max_message_size, info.operation_ms)
            second = Thread(target=operate, args=(channel,))
            second.start()
            assert not operation_started.wait(timeout=0.05)
        finally:
            allow_read.set()
            first.join(timeout=3)
            if second is not None and second.ident is not None:
                second.join(timeout=3)
        assert not first.is_alive() and (second is None or not second.is_alive())
        assert not errors
        assert operation_started.is_set()


def test_public_info_session_mismatch_invalidates_channel_use(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter(bus_io=True) as adapter:
        channel = HidI2cChannel(adapter, adapter.get_i2c_info(0), rate_hz=100_000)
        changed = bytearray(module.handle.features[0x20])
        changed[4:6] = (43).to_bytes(2, "little")
        module.handle.features[0x20] = bytes(changed)
        with pytest.raises(SessionMismatchError):
            adapter._read_feature(0x20)
        with pytest.raises(SessionMismatchError):
            channel.transfer(0x50, b"\x10", 0)
        assert module.handle.output == []


@pytest.mark.parametrize("report_id", [0x20, 0x40])
def test_ready_to_clock_not_set_on_public_info_fences_peer_output(monkeypatch, report_id):
    module = install_fake_hid(monkeypatch)
    info = bytearray(module.handle.features[report_id])
    info[1] = 0
    module.handle.features[report_id] = bytes(info)
    with open_adapter(bus_io=True) as adapter:
        if report_id == 0x20:
            HidI2cChannel(adapter, adapter.get_i2c_info(0), rate_hz=None)
        else:
            HidSpiChannel(adapter, adapter.get_spi_info(0), 0, no_external_selects=True)
        if report_id == 0x40:
            peer_i2c = HidI2cChannel(adapter, adapter.get_i2c_info(0), rate_hz=None)

            def operation():
                return peer_i2c.transfer(0x50, b"\x10", 0)
        else:
            peer_spi = HidSpiChannel(adapter, adapter.get_spi_info(0), 0, no_external_selects=True)

            def operation():
                return peer_spi.exchange(0, 0, False, False, None, b"\x10", 0)

        info[1] = 3
        module.handle.features[report_id] = bytes(info)

        with pytest.raises(SessionMismatchError, match="clock state changed"):
            adapter._read_feature(report_id)
        with pytest.raises(SessionMismatchError, match="rediscovery"):
            operation()
        assert module.handle.output == []


@pytest.mark.parametrize(
    ("report_id", "offset", "mask"),
    [
        (0x20, 2, 0x04),
        (0x40, 3, 0x01),
    ],
)
def test_info_capability_change_invalidates_session_even_after_invalid_snapshot(
    monkeypatch, report_id, offset, mask
):
    module = install_fake_hid(monkeypatch)
    with open_adapter(bus_io=True) as adapter:
        channel = HidI2cChannel(adapter, adapter.get_i2c_info(0), rate_hz=100_000)
        if report_id == 0x40:
            HidSpiChannel(adapter, adapter.get_spi_info(0), 0, no_external_selects=True)
        original = module.handle.features[report_id]
        invalid = bytearray(original)
        invalid[1] = 0xFF
        module.handle.features[report_id] = bytes(invalid)
        with pytest.raises(ValueError, match="invalid .* INFO"):
            adapter._read_feature(report_id)

        changed = bytearray(original)
        changed[offset] ^= mask
        module.handle.features[report_id] = bytes(changed)
        with pytest.raises(SessionMismatchError, match="capabilities changed"):
            adapter._read_feature(report_id)
        with pytest.raises(SessionMismatchError):
            channel.transfer(0x50, b"\x10", 0)
        assert module.handle.output == []


def test_spi_info_allows_committed_polarity_to_change(monkeypatch):
    module = install_fake_hid(monkeypatch)
    with open_adapter(bus_io=True) as adapter:
        changed = bytearray(module.handle.features[0x40])
        changed[29] ^= 0x01
        module.handle.features[0x40] = bytes(changed)
        adapter._read_feature(0x40)
        assert adapter.get_spi_info(0).capabilities.cs_high == changed[29]


@pytest.mark.parametrize("report_id", [0x20, 0x40])
@pytest.mark.parametrize("state", [1, 2, 0xFF])
def test_unusable_public_info_blocks_subsequent_bus_output(monkeypatch, report_id, state):
    module = install_fake_hid(monkeypatch)
    with open_adapter(bus_io=True) as adapter:
        if report_id == 0x20:
            i2c = HidI2cChannel(adapter, adapter.get_i2c_info(0), rate_hz=100_000)

            def operation():
                return i2c.transfer(0x50, b"\x10", 0)
        else:
            spi = HidSpiChannel(adapter, adapter.get_spi_info(0), 0, no_external_selects=True)

            def operation():
                return spi.exchange(0, 0, False, False, 1_000_000, b"\x10", 0)

        changed = bytearray(module.handle.features[report_id])
        changed[1] = state
        module.handle.features[report_id] = bytes(changed)
        if state == 0xFF:
            with pytest.raises(ValueError, match="invalid .* INFO"):
                adapter._read_feature(report_id)
        else:
            adapter._read_feature(report_id)
        with pytest.raises(
            ValueError if state == 0xFF else (TransportError, UnsupportedOperationError)
        ):
            operation()
        assert module.handle.output == []


@pytest.mark.parametrize("restore_before_operation", [False, True])
@pytest.mark.parametrize("via_channel", [False, True])
def test_public_info_clock_validation_uses_latest_validated_rate(
    monkeypatch, restore_before_operation, via_channel
):
    module = install_fake_hid(monkeypatch)
    responses = deque()

    def write(report):
        module.handle.output.append(bytes(report))
        request = StreamHeader.decode(report[4 : 4 + report[3]])
        payload = b""
        if request.cmd == 0x21:
            payload = bytes(report[14:18])
            info = bytearray(module.handle.features[0x20])
            info[1] = 0
            info[8:12] = payload
            module.handle.features[0x20] = bytes(info)
        response = (
            StreamHeader(
                request.seq,
                request.cmd,
                0,
                request.write_count,
                request.read_count,
                request.target,
            ).encode()
            + payload
        )
        responses.extend(fragment_message(report[0], response, 42))
        return len(report)

    monkeypatch.setattr(module.handle, "write", write)
    monkeypatch.setattr(
        module.handle, "read", lambda _size, _timeout: responses.popleft(), raising=False
    )
    with open_adapter(bus_io=True) as adapter:
        channel = HidI2cChannel(adapter, adapter.get_i2c_info(0), rate_hz=100_000)
        channel.set_clock(100_000)
        channel.transfer(0x50, b"\x10", 0)
        channel.transfer(0x50, b"\x11", 0)
        changed = bytearray(module.handle.features[0x20])
        changed[8:12] = (400_000).to_bytes(4, "little")
        module.handle.features[0x20] = bytes(changed)
        if via_channel:
            channel.read_info()
        else:
            adapter._read_feature(0x20)
        if restore_before_operation:
            changed[8:12] = (100_000).to_bytes(4, "little")
            module.handle.features[0x20] = bytes(changed)
            if via_channel:
                channel.read_info()
            else:
                adapter._read_feature(0x20)
        if not restore_before_operation:
            with pytest.raises(UnsupportedOperationError, match="rate does not match"):
                channel.transfer(0x50, b"\x20", 0)
            channel.set_clock(100_000)
        channel.transfer(0x50, b"\x20", 0)
    commands = [StreamHeader.decode(report[4:]).cmd for report in module.handle.output]
    assert commands == (
        [0x21, 0x20, 0x20, 0x20] if restore_before_operation else [0x21, 0x20, 0x20, 0x21, 0x20]
    )


def test_matching_public_info_drift_preserves_pending_clock_confirmation(monkeypatch):
    module = install_fake_hid(monkeypatch)
    responses = deque()

    def write(report):
        module.handle.output.append(bytes(report))
        request = StreamHeader.decode(report[4 : 4 + report[3]])
        payload = b""
        if request.cmd == 0x21:
            payload = bytes(report[14:18])
            info = bytearray(module.handle.features[0x20])
            info[1] = 0
            info[8:12] = payload
            module.handle.features[0x20] = bytes(info)
        response = (
            StreamHeader(
                request.seq,
                request.cmd,
                0,
                request.write_count,
                request.read_count,
                request.target,
            ).encode()
            + payload
        )
        responses.extend(fragment_message(report[0], response, 42))
        return len(report)

    monkeypatch.setattr(module.handle, "write", write)
    monkeypatch.setattr(
        module.handle, "read", lambda _size, _timeout: responses.popleft(), raising=False
    )
    with open_adapter(bus_io=True) as adapter:
        channel = HidI2cChannel(adapter, adapter.get_i2c_info(0), rate_hz=100_000)
        confirm_info = channel._transport.confirm_info

        def interrupt(_verify):
            raise KeyboardInterrupt()

        monkeypatch.setattr(channel._transport, "confirm_info", interrupt)
        with pytest.raises(KeyboardInterrupt):
            channel.set_clock(100_000)
        monkeypatch.setattr(channel._transport, "confirm_info", confirm_info)
        confirmed = []
        checked_info_read = channel._transport.checked_info_read

        def verify_info(read):
            snapshot = checked_info_read(read)
            confirmed.append(snapshot.clock_hz)
            return snapshot

        monkeypatch.setattr(channel._transport, "checked_info_read", verify_info)
        info = bytearray(module.handle.features[0x20])
        info[8:12] = (400_000).to_bytes(4, "little")
        module.handle.features[0x20] = bytes(info)
        adapter._read_feature(0x20)
        info[8:12] = (100_000).to_bytes(4, "little")
        module.handle.features[0x20] = bytes(info)
        adapter._read_feature(0x20)
        channel.transfer(0x50, b"\x20", 0)
        assert confirmed == [100_000]
    commands = [StreamHeader.decode(report[4:]).cmd for report in module.handle.output]
    assert commands == [0x21, 0x20]


def test_public_info_drift_during_pending_spi_clock_check_requires_verification(monkeypatch):
    module = install_fake_hid(monkeypatch)
    responses = deque()

    def write(report):
        module.handle.output.append(bytes(report))
        request = StreamHeader.decode(report[4 : 4 + report[3]])
        payload = b""
        info = bytearray(module.handle.features[0x40])
        if request.cmd == 0x43:
            payload = bytes(report[14:19])
            info[29:34] = bytes((payload[0], payload[1], payload[4], payload[2], payload[3]))
        elif request.cmd == 0x41:
            payload = bytes(report[14:18])
            info[1] = 0
            info[8:12] = payload
        module.handle.features[0x40] = bytes(info)
        response = (
            StreamHeader(
                request.seq,
                request.cmd,
                0,
                request.write_count,
                request.read_count,
                request.target,
            ).encode()
            + payload
        )
        responses.extend(fragment_message(report[0], response, 64))
        return len(report)

    monkeypatch.setattr(module.handle, "write", write)
    monkeypatch.setattr(
        module.handle, "read", lambda _size, _timeout: responses.popleft(), raising=False
    )
    with open_adapter(bus_io=True) as adapter:
        channel = HidSpiChannel(adapter, adapter.get_spi_info(0), 0, no_external_selects=True)
        channel.set_config(SpiSettings(0))
        confirm_info = channel._transport.confirm_info

        def interrupt_clock(verify):
            if StreamHeader.decode(module.handle.output[-1][4:]).cmd == 0x41:
                raise KeyboardInterrupt()
            return confirm_info(verify)

        monkeypatch.setattr(channel._transport, "confirm_info", interrupt_clock)
        with pytest.raises(KeyboardInterrupt):
            channel.set_clock(1_000_000)
        monkeypatch.setattr(channel._transport, "confirm_info", confirm_info)
        info = bytearray(module.handle.features[0x40])
        info[8:12] = (500_000).to_bytes(4, "little")
        module.handle.features[0x40] = bytes(info)
        adapter._read_feature(0x40)
        info[8:12] = (1_000_000).to_bytes(4, "little")
        module.handle.features[0x40] = bytes(info)
        adapter._read_feature(0x40)
        channel.exchange(0, 0, False, False, 1_000_000, b"\x20", 0, settings=SpiSettings(0))
    commands = [StreamHeader.decode(report[4:]).cmd for report in module.handle.output]
    assert commands == [0x43, 0x41, 0x40]


@pytest.mark.parametrize("restore_before_operation", [False, True])
def test_public_spi_settings_drift_requires_explicit_configuration(
    monkeypatch, restore_before_operation
):
    module = install_fake_hid(monkeypatch)
    responses = deque()

    def write(report):
        module.handle.output.append(bytes(report))
        request = StreamHeader.decode(report[4 : 4 + report[3]])
        payload = b""
        info = bytearray(module.handle.features[0x40])
        if request.cmd == 0x43:
            payload = bytes(report[14:19])
            info[29:34] = bytes((payload[0], payload[1], payload[4], payload[2], payload[3]))
        elif request.cmd == 0x41:
            payload = bytes(report[14:18])
            info[1] = 0
            info[8:12] = payload
        module.handle.features[0x40] = bytes(info)
        response = (
            StreamHeader(
                request.seq,
                request.cmd,
                0,
                request.write_count,
                request.read_count,
                request.target,
            ).encode()
            + payload
        )
        responses.extend(fragment_message(report[0], response, 64))
        return len(report)

    monkeypatch.setattr(module.handle, "write", write)
    monkeypatch.setattr(
        module.handle, "read", lambda _size, _timeout: responses.popleft(), raising=False
    )
    with open_adapter(bus_io=True) as adapter:
        channel = HidSpiChannel(adapter, adapter.get_spi_info(0), 0, no_external_selects=True)
        channel.set_config(SpiSettings(0))
        channel.set_clock(1_000_000)
        channel.exchange(0, 0, False, False, 1_000_000, b"\x10", 0, settings=SpiSettings(0))
        channel.exchange(0, 0, False, False, 1_000_000, b"\x11", 0, settings=SpiSettings(0))
        changed = bytearray(module.handle.features[0x40])
        changed[31] = 4
        module.handle.features[0x40] = bytes(changed)
        adapter._read_feature(0x40)
        if restore_before_operation:
            changed[31] = 0
            module.handle.features[0x40] = bytes(changed)
            adapter._read_feature(0x40)
        if not restore_before_operation:
            with pytest.raises(UnsupportedOperationError, match="settings do not match"):
                channel.exchange(0, 0, False, False, 1_000_000, b"\x20", 0, settings=SpiSettings(0))
            channel.set_config(SpiSettings(0))
        channel.exchange(0, 0, False, False, 1_000_000, b"\x20", 0, settings=SpiSettings(0))
    commands = [StreamHeader.decode(report[4:]).cmd for report in module.handle.output]
    expected = [0x43, 0x41, 0x40, 0x40]
    if not restore_before_operation:
        expected.append(0x43)
    assert commands == [*expected, 0x40]


@pytest.mark.parametrize("report_id", [0x20, 0x40])
@pytest.mark.parametrize("state", [1, 2])
@pytest.mark.parametrize("observed_at", ["first_read", "before_registration", "after_registration"])
def test_untracked_reset_keeps_channel_blocked_after_ready(
    monkeypatch, observed_at, state, report_id
):
    module = install_fake_hid(monkeypatch)
    if observed_at == "first_read":
        resetting = bytearray(module.handle.features[report_id])
        resetting[1] = state
        module.handle.features[report_id] = bytes(resetting)

    with open_adapter(bus_io=True) as adapter:

        def make_channel():
            if report_id == 0x20:
                return HidI2cChannel(adapter, adapter.get_i2c_info(0), rate_hz=100_000)
            return HidSpiChannel(adapter, adapter.get_spi_info(0), 0, no_external_selects=True)

        channel = make_channel() if observed_at == "after_registration" else None
        if observed_at != "first_read":
            resetting = bytearray(module.handle.features[report_id])
            resetting[1] = state
            module.handle.features[report_id] = bytes(resetting)
        adapter._read_feature(report_id)
        ready = bytearray(module.handle.features[report_id])
        ready[1] = 0
        module.handle.features[report_id] = bytes(ready)
        adapter._read_feature(report_id)
        if channel is None:
            channel = make_channel()
        with pytest.raises(TransportError, match="unresolved"):
            if report_id == 0x20:
                channel.transfer(0x50, b"\x10", 0)
            else:
                channel.exchange(0, 0, False, False, 1_000_000, b"\x10", 0)
        with pytest.raises(TransportError, match="unresolved"):
            channel._transport.exchange(lambda _: None)
        assert module.handle.output == []
