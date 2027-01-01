# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

import asyncio
import gc
import sys
from concurrent.futures import CancelledError
from dataclasses import replace

import pytest

from openhidbus import (
    CompletionUnknownError,
    DeviceError,
    DeviceIdentity,
    NotFoundError,
    SessionMismatchError,
    SpiCapabilities,
    SpiDev,
    SpiExchangeResult,
    SpiInfo,
    TransportError,
    UnsupportedOperationError,
)
from openhidbus.spi import verify_spidev_settings
from tests.backend.channel_fakes import ReportAdapter
from tests.fixtures import identity_report, spi_info_report
from tests.spi.fakes import FakeSpiChannel


def _spidev_info():
    report = bytearray(spi_info_report())
    report[30] = 0
    report[31] = 0
    report[32:34] = b"\x00\x00"
    return report


@pytest.mark.parametrize(
    ("offset", "value"),
    [
        (29, 1),  # polarity differs from the trusted board mask
        (30, 1),  # automatic select disabled
        (30, 2),  # three-wire enabled
        (31, 1),  # word delay
        (32, 1),  # post-transfer delay
    ],
)
def test_spidev_settings_reject_changes_from_compatible_info(offset, value):
    identity = DeviceIdentity.from_report(identity_report())
    report = _spidev_info()
    verify_spidev_settings(SpiInfo.from_report(identity, 0, bytes(report)), 2)
    report[offset] = value
    with pytest.raises(UnsupportedOperationError):
        verify_spidev_settings(SpiInfo.from_report(identity, 0, bytes(report)), 2)


def test_spidev_settings_accept_unsupported_word_delay_sentinel():
    report = _spidev_info()
    report[3] &= ~0x10
    report[31] = 0xFF
    info = SpiInfo.from_report(DeviceIdentity.from_report(identity_report()), 0, bytes(report))
    verify_spidev_settings(info, 2)
    with pytest.raises(ValueError):
        verify_spidev_settings(info, True)


def test_full_duplex_read_write_and_select_settings():
    channel = FakeSpiChannel()
    with SpiDev(channel, 1) as spi:
        spi.mode = 3
        spi.lsbfirst = True
        spi.cshigh = True
        spi.max_speed_hz = 500_000
        assert spi.xfer2([0x9F, 0]) == [0, 1]
        assert spi.committed_speed_hz == 500_000
        assert spi.readbytes(2) == [0, 1]
        spi.writebytes2([0xAA])
    assert channel.calls == [
        (1, 3, True, True, 500_000, b"\x9f\x00", 2),
        (1, 3, True, True, 500_000, b"", 2),
        (1, 3, True, True, 500_000, b"\xaa", 0),
    ]
    assert channel.closed == 1


def test_xfer_returns_received_bytes_like_spidev():
    with SpiDev(FakeSpiChannel(), 0) as spi:
        values = [0x9F, 0]
        assert spi.xfer2(values) is values
        assert values == [0, 1]
        assert spi.xfer((0x9F, 0)) == (0, 1)
        assert spi.xfer(b"\x9f\x00") == [0, 1]
        assert spi.xfer3([0x9F, 0]) == (0, 1)

        class Values(list):
            pass

        subclassed = Values([0x9F, 0])
        assert spi.xfer(subclassed) is subclassed
        assert subclassed == [0, 1]


def test_per_transfer_speed_and_clock_ceiling():
    channel = FakeSpiChannel()
    with SpiDev(channel, 0) as spi:
        spi.max_speed_hz = 500_000
        assert spi.xfer([1], speed_hz=2**40) == [0]
        assert channel.calls[0][4] == 0xFFFFFFFF
        assert spi.max_speed_hz == 500_000
        spi.xfer3([1])
        assert channel.calls[1][4] == 500_000
        assert spi.max_speed_hz == 500_000


def test_unsupported_and_invalid_requests_do_not_touch_bus():
    channel = FakeSpiChannel()
    with SpiDev(channel, 0) as spi:
        spi.max_speed_hz = 500_000
        for operation, error in [
            (lambda: setattr(spi, "mode", 2), UnsupportedOperationError),
            (lambda: setattr(spi, "mode", 4), ValueError),
            (lambda: setattr(spi, "cshigh", True), UnsupportedOperationError),
            (lambda: setattr(spi, "bits_per_word", 16), UnsupportedOperationError),
            (lambda: setattr(spi, "no_cs", True), UnsupportedOperationError),
            (lambda: spi.xfer([1], delay_usec=1), UnsupportedOperationError),
            (lambda: spi.xfer([1], bits_per_word=16), UnsupportedOperationError),
            (lambda: spi.xfer([1], speed_hz=99_999), ValueError),
            (lambda: spi.xfer([]), ValueError),
            (lambda: spi.xfer([256]), ValueError),
            (lambda: spi.xfer3([1] * 9), ValueError),
            (lambda: spi.writebytes2([1] * 9), ValueError),
            (lambda: spi.readbytes(9), ValueError),
            (lambda: spi.readbytes(0), ValueError),
        ]:
            with pytest.raises(error):
                operation()
    assert channel.calls == []


def test_active_high_starts_from_and_must_match_board_wiring():
    channel = FakeSpiChannel()
    with SpiDev(channel, 1) as spi:
        assert spi.cshigh is True
        with pytest.raises(UnsupportedOperationError):
            spi.cshigh = False
    assert not channel.calls


def test_omitted_speed_is_resolved_by_channel():
    channel = FakeSpiChannel()
    channel.current_clock_hz = 300_000
    with SpiDev(channel, 0) as spi:
        assert spi.xfer([1]) == [0]
        assert spi.committed_speed_hz == 300_000
    assert channel.calls[0][4] is None


def test_spidev_rejects_invalid_board_polarity_before_use():
    channel = FakeSpiChannel()
    channel.board_polarity_mask = 4
    with pytest.raises(ValueError, match="polarity mask"):
        SpiDev(channel, 0)
    assert channel.calls == []


@pytest.mark.parametrize("owned", [False, True])
@pytest.mark.parametrize("explicit_mask", [False, True])
def test_open_binds_board_safety_without_device_configuration(monkeypatch, owned, explicit_mask):
    import openhidbus.ohbp as ohbp

    identity = DeviceIdentity.from_report(identity_report())
    info = replace(SpiInfo.from_report(identity, 0, spi_info_report()), state=0, settings=0)
    adapter = ReportAdapter(spi_info=info)
    selected = []
    closed = []
    monkeypatch.setattr(ohbp, "get_adapter", lambda selector: selected.append(selector) or adapter)
    monkeypatch.setattr(adapter, "close", lambda **kwargs: closed.append(kwargs))
    options = {"cs_polarity_mask": info.capabilities.cs_high} if explicit_mask else {}
    if not owned:
        options["adapter"] = adapter
    with SpiDev(0, 0, **options) as spi:
        assert adapter._spi_channel(0).board_polarity_mask == info.capabilities.cs_high
        assert adapter.commands == []
        assert spi.xfer2([1]) == [0xA5]
    assert adapter.commands == [0x40]
    assert selected == ([None] if owned else [])
    assert closed == []


def test_open_does_not_replace_preexisting_board_safety():
    identity = DeviceIdentity.from_report(identity_report())
    info = replace(SpiInfo.from_report(identity, 0, spi_info_report()), state=0, settings=0)
    adapter = ReportAdapter(spi_info=info)
    adapter.spi_setup(0, info.capabilities.cs_high, no_external_selects=True)
    engine = adapter._spi_channel(0)
    with SpiDev(0, 0, adapter=adapter, cs_polarity_mask=info.capabilities.cs_high) as spi:
        assert adapter._spi_channel(0) is engine
        assert adapter.commands == []
        assert spi.xfer2([1]) == [0xA5]
    adapter.commands.clear()
    with pytest.raises(UnsupportedOperationError, match="already bound"):
        SpiDev(0, 0, adapter=adapter, cs_polarity_mask=info.capabilities.cs_high ^ 1)
    assert adapter._spi_channel(0) is engine
    assert adapter.commands == []


def test_open_path_binds_declared_polarity_without_changing_device():
    identity = DeviceIdentity.from_report(identity_report())
    info = replace(SpiInfo.from_report(identity, 0, spi_info_report()), state=3, settings=0)
    adapter = ReportAdapter(spi_info=info)
    with SpiDev(adapter=adapter, cs_polarity_mask=0) as spi:
        spi.open_path("/dev/spidev0.0")
        assert adapter._spi_channel(0).board_polarity_mask == 0
        assert adapter.commands == []
        with pytest.raises(UnsupportedOperationError, match="not Ready"):
            spi.xfer2([1])
        assert adapter.commands == []


@pytest.mark.parametrize(
    "response",
    [
        b"bad",
        SpiExchangeResult(b"", 500_000),
        SpiExchangeResult(b"\x00", 500_001),
        SpiExchangeResult(b"\x00", 99_999),
        OSError("disconnected"),
        CompletionUnknownError("timeout"),
    ],
)
def test_invalid_or_uncertain_completion_invalidates_without_retry(response):
    channel = FakeSpiChannel()
    channel.response = response
    with SpiDev(channel, 0) as spi:
        spi.max_speed_hz = 500_000
        with pytest.raises(CompletionUnknownError):
            spi.xfer([1])
        assert len(channel.calls) == 1
        channel.response = None
        assert spi.xfer([1]) == [0]
    assert len(channel.calls) == 2
    assert channel.invalidated == 1 and channel.closed == 1


def test_plain_transport_error_after_spi_call_means_unknown_completion():
    channel = FakeSpiChannel()
    failure = TransportError("invalid response")
    channel.response = failure
    with SpiDev(channel, 0) as spi:
        spi.max_speed_hz = 500_000
        with pytest.raises(CompletionUnknownError) as caught:
            spi.xfer([1])
    assert caught.value.__cause__ is failure
    assert channel.invalidated == 1
    assert len(channel.calls) == 1


def test_session_mismatch_preserves_type_and_affected_channels():
    channel = FakeSpiChannel()
    failure = SessionMismatchError("session changed")
    failure.affected_report_ids = (0x21,)
    channel.response = failure
    with SpiDev(channel, 0) as spi:
        spi.max_speed_hz = 500_000
        with pytest.raises(SessionMismatchError) as caught:
            spi.xfer([1])
        assert caught.value is failure
        assert caught.value.affected_report_ids == (0x21,)
    assert channel.invalidated == 1
    assert len(channel.calls) == 1


@pytest.mark.parametrize("failure_type", [RuntimeError, ValueError])
def test_unexpected_spi_failure_invalidates_and_preserves_cause(failure_type):
    channel = FakeSpiChannel()
    failure = failure_type("unexpected channel failure")
    channel.response = failure
    with SpiDev(channel, 0) as spi:
        spi.max_speed_hz = 500_000
        with pytest.raises(CompletionUnknownError) as caught:
            spi.xfer([1])
    assert caught.value.__cause__ is failure
    assert channel.invalidated == 1
    assert len(channel.calls) == 1


def test_known_spi_unsupported_operation_keeps_type_and_does_not_invalidate():
    channel = FakeSpiChannel()
    failure = UnsupportedOperationError("not supported")
    channel.response = failure
    with SpiDev(channel, 0) as spi:
        spi.max_speed_hz = 500_000
        with pytest.raises(UnsupportedOperationError) as caught:
            spi.xfer([1])
    assert caught.value is failure
    assert channel.invalidated == 0


@pytest.mark.parametrize(
    "interruption_type", [KeyboardInterrupt, asyncio.CancelledError, CancelledError]
)
def test_interrupted_spi_call_invalidates_without_retry(monkeypatch, interruption_type):
    channel = FakeSpiChannel()
    failure = interruption_type()
    calls = []

    def interrupt(*args):
        calls.append(args)
        raise failure

    monkeypatch.setattr(channel, "exchange", interrupt)
    with SpiDev(channel, 0) as spi:
        spi.max_speed_hz = 500_000
        with pytest.raises(interruption_type) as caught:
            spi.xfer([1])
        assert channel.invalidated == 1
    assert caught.value is failure
    assert channel.invalidated == 1
    assert len(calls) == 1


def test_peer_error_preserves_status_and_progress():
    channel = FakeSpiChannel()
    channel.response = DeviceError(0x14, 1, b"\xff")
    with SpiDev(channel, 0) as spi:
        spi.max_speed_hz = 500_000
        with pytest.raises(DeviceError) as exc:
            spi.xfer([1, 2])
    assert (exc.value.status, exc.value.write_count, exc.value.read_data) == (0x14, 1, b"\xff")
    assert "outcome unknown" not in str(exc.value)
    assert channel.invalidated == 0
    assert len(channel.calls) == 1


@pytest.mark.parametrize(
    "failure",
    [
        CompletionUnknownError("timeout"),
        DeviceError(0x14, 1, b"\xff"),
    ],
)
def test_cleanup_failure_preserves_spi_operation_error(monkeypatch, failure):
    channel = FakeSpiChannel()
    channel.response = failure
    cleanup = OSError("close failed")

    def fail_close():
        raise cleanup

    monkeypatch.setattr(channel, "close", fail_close)
    with pytest.raises(type(failure)) as caught, SpiDev(channel, 0) as spi:
        spi.max_speed_hz = 500_000
        spi.xfer([1])
    assert caught.value is failure
    assert caught.value.cleanup_errors == (cleanup,)
    assert len(channel.calls) == 1


@pytest.mark.parametrize(
    "failure",
    [
        OSError("lost"),
        RuntimeError("unexpected"),
        CompletionUnknownError("timeout"),
        SessionMismatchError("session changed"),
        b"",
    ],
)
def test_invalidation_failure_preserves_spi_error(monkeypatch, failure):
    channel = FakeSpiChannel()
    channel.response = failure
    invalidate_error = OSError("invalidation failed")
    if isinstance(failure, SessionMismatchError):
        failure.affected_report_ids = (0x21,)

    def fail_invalidate():
        raise invalidate_error

    monkeypatch.setattr(channel, "invalidate", fail_invalidate)
    with SpiDev(channel, 0) as spi:
        spi.max_speed_hz = 500_000
        expected = (
            SessionMismatchError
            if isinstance(failure, SessionMismatchError)
            else CompletionUnknownError
        )
        with pytest.raises(expected) as caught:
            spi.xfer([1])
    assert caught.value.cleanup_errors == (invalidate_error,)
    if isinstance(failure, (CompletionUnknownError, SessionMismatchError)):
        assert caught.value is failure
        if isinstance(failure, SessionMismatchError):
            assert caught.value.affected_report_ids == (0x21,)
    elif isinstance(failure, (OSError, RuntimeError)):
        assert caught.value.__cause__ is failure
    assert len(channel.calls) == 1


def test_close_failure_without_primary_error_is_raised(monkeypatch):
    channel = FakeSpiChannel()
    failure = OSError("close failed")

    def fail_close():
        raise failure

    monkeypatch.setattr(channel, "close", fail_close)
    with pytest.raises(OSError) as caught, SpiDev(channel, 0):
        pass
    assert caught.value is failure


def test_capability_validation_and_invalid_chip_select():
    with pytest.raises(ValueError):
        SpiCapabilities(8, 8, 8, 19, 100, 1000, 1, 2, 4)
    with pytest.raises(ValueError):
        SpiCapabilities(9, 8, 8, 19, 100, 1000, 1, 1)
    with pytest.raises(NotFoundError):
        SpiDev(FakeSpiChannel(), 2)
    with pytest.raises(ValueError):
        SpiDev(FakeSpiChannel(), -1)


def test_unsupported_bit_order_is_rejected_before_exchange():
    caps = SpiCapabilities(8, 8, 8, 19, 100_000, 1_000_000, 1, 1)
    channel = FakeSpiChannel(caps=caps)
    with SpiDev(channel, 0) as spi:
        spi.max_speed_hz = 500_000
        with pytest.raises(UnsupportedOperationError):
            spi.lsbfirst = True
    assert not channel.calls


def test_ceiling_above_maximum_requires_maximum_committed_clock():
    channel = FakeSpiChannel()
    channel.response = SpiExchangeResult(b"\x00", 500_000)
    with SpiDev(channel, 0) as spi:
        spi.max_speed_hz = 2_000_000
        assert spi.xfer([0]) == [0]
        assert spi.max_speed_hz == 2_000_000
        assert spi.committed_speed_hz == 500_000
    assert len(channel.calls) == 1
    assert channel.invalidated == 0


@pytest.mark.parametrize("name", ["no_cs", "threewire", "loop", "read0", "mosi_idle_low"])
def test_unimplemented_spi_settings_read_false_and_reject_enabling_without_io(name):
    channel = FakeSpiChannel()
    with SpiDev(channel, 0) as spi:
        assert getattr(spi, name) is False
        setattr(spi, name, False)
        with pytest.raises(UnsupportedOperationError):
            setattr(spi, name, True)
        with pytest.raises(TypeError):
            setattr(spi, name, 0)
        assert channel.calls == []
        assert channel.closed == 0


def test_spi_open_on_bound_device_preserves_injected_channel():
    channel = FakeSpiChannel()
    with SpiDev(channel, 0) as spi:
        with pytest.raises(ValueError, match="already open"):
            spi.open(0, 0)
        with pytest.raises(ValueError, match="already open"):
            spi.open_path("/dev/spidev0.0")
        assert channel.calls == []
        assert channel.closed == 0
        spi.max_speed_hz = 500_000
        assert spi.xfer([1]) == [0]
    assert len(channel.calls) == 1


def test_unbound_spi_fails_explicitly_without_io():
    with SpiDev() as spi:
        with pytest.raises(ValueError, match="nonnegative"):
            spi.open(-1, 0)
        for path in ("/logical/spi", "/dev/spidev0", "/dev/spidevx.0"):
            with pytest.raises(ValueError, match="spidevB.C"):
                spi.open_path(path)
        with pytest.raises(ValueError, match="not open"):
            spi.xfer([1])
        with pytest.raises(ValueError, match="not open"):
            spi.max_speed_hz = 500_000
    spi.close()
    with pytest.raises(ValueError, match="closed"):
        spi.xfer([1])
    with pytest.raises(ValueError, match="requires"):
        SpiDev(client=0)
    with pytest.raises(TypeError, match="SPI bus type float"):
        SpiDev(1.5, 0)


def test_spidev_accepts_upstream_keywords_and_has_no_file_descriptor():
    channel = FakeSpiChannel()
    with SpiDev(bus=channel, client=0) as spi:
        with pytest.raises(UnsupportedOperationError):
            spi.fileno()
        with pytest.raises(ValueError, match="positive"):
            spi.readbytes(0)
    assert channel.calls == []


def test_failed_spidev_construction_does_not_fail_finalization(monkeypatch):
    unraisable = []
    monkeypatch.setattr(sys, "unraisablehook", unraisable.append)
    with pytest.raises(TypeError):
        SpiDev(device=0)
    gc.collect()
    assert unraisable == []
