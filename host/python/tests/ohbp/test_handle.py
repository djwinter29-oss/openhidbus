# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2027 Ji Dong

"""OHBP derives report mappings and exposes decoded Feature information."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from openhidbus.errors import (
    DeviceError,
    NotFoundError,
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
)
from openhidbus.ohbp import Adapter
from openhidbus.ohbp._adapter import DeviceIdentity
from openhidbus.ohbp._frame import fragment_message
from openhidbus.ohbp._stream import StreamHeader
from tests.backend.channel_fakes import ReportAdapter
from tests.fixtures import i2c_info_report, identity_report, spi_info_report


class ReportHandle(Adapter):
    def __init__(self, identity=None):
        super().__init__(
            SimpleNamespace(
                identity=identity or DeviceIdentity.from_report(identity_report()),
                complete_discovery=lambda **kwargs: None,
            )
        )
        self.reads = []
        self.writes = []
        self.failure = None
        self.reports = {
            0x01: identity_report(),
            0x02: b"\x02\x01" + bytes(62),
            0x20: i2c_info_report(),
            0x40: spi_info_report(),
        }

    def _read_feature(self, report_id, *, diagnostic=False):
        self.reads.append((report_id, diagnostic))
        return self.reports.get(report_id, bytes((report_id,)) + bytes(63))

    def _write_feature(self, report_id, payload):
        self.writes.append((report_id, payload))
        return len(payload) + 1

    def close(self, *, native_wait_timeout=None):
        pass

    def _channel(self, report_id, max_message_size, operation_ms):
        raise UnsupportedOperationError("test handle has no channel Output")

    def _existing_channel(self, report_id):
        return None

    def _fail_identity(self, error):
        self.failure = error


def _stream_adapter(bus):
    identity = DeviceIdentity.from_report(identity_report())
    if bus == "i2c":
        from openhidbus.ohbp import I2cInfo

        info = replace(I2cInfo.from_report(identity, 0, i2c_info_report()), state=0)
        return ReportAdapter(i2c_info=info), 0x20, 0x50
    from openhidbus.ohbp import SpiInfo

    info = replace(SpiInfo.from_report(identity, 0, spi_info_report()), state=0, settings=0)
    adapter = ReportAdapter(spi_info=info)
    adapter.spi_setup(0, info.capabilities.cs_high, no_external_selects=True)
    return adapter, 0x40, int(bool(info.capabilities.cs_high & 1)) << 11


@pytest.mark.parametrize("bus", ["i2c", "spi"])
@pytest.mark.parametrize("write,read_length", [(b"\x10", 2), (b"\x10", 0), (b"", 2)])
def test_stream_send_returns_bytes_and_allocates_sequences(bus, write, read_length):
    adapter, command, target = _stream_adapter(bus)
    sequences = []
    write_report = adapter._write_report

    def capture(report):
        sequences.append(StreamHeader.decode(report[4 : 4 + report[3]]).seq)
        return write_report(report)

    adapter._write_report = capture
    expected = (b"\x00" if bus == "i2c" else b"\xa5") * read_length
    assert adapter.send(0, command, write, read_length, target=target) == expected
    assert adapter.send(0, command, write, read_length, target=target) == expected
    assert sequences == [1, 2]
    assert adapter.commands == [command, command]


def test_stream_send_encodes_explicit_ten_bit_i2c_address():
    from openhidbus.ohbp import I2cInfo

    report = bytearray(i2c_info_report())
    report[2] |= 1
    info = replace(
        I2cInfo.from_report(DeviceIdentity.from_report(identity_report()), 0, bytes(report)),
        state=0,
    )
    adapter = ReportAdapter(i2c_info=info)
    write_report = adapter._write_report
    targets = []

    def capture(report):
        targets.append(StreamHeader.decode(report[4 : 4 + report[3]]).target)
        return write_report(report)

    adapter._write_report = capture
    assert adapter.send(0, 0x20, b"\x10", target=0x8050) == b""
    assert targets == [0x8050]


@pytest.mark.parametrize("read_probe", [False, True])
def test_stream_send_i2c_probe_uses_the_requested_wire_form(read_probe):
    adapter, command, target = _stream_adapter("i2c")
    requests = []

    def write_report(report):
        request = StreamHeader.decode(report[4 : 4 + report[3]])
        requests.append(request)
        response = StreamHeader(request.seq, request.cmd, 0, 0, 0, request.target).encode()
        adapter.responses.extend(fragment_message(report[0], response, 64))
        return len(report)

    adapter._write_report = write_report
    assert adapter.send(0, command, target=target, read_probe=read_probe) == b""
    assert len(requests) == 1
    assert requests[0].write_count == (0xFFFF if read_probe else 0)
    assert requests[0].read_count == 0


@pytest.mark.parametrize("bus", ["i2c", "spi"])
def test_stream_send_checks_clock_expectations_without_configuring(bus):
    adapter, command, target = _stream_adapter(bus)
    info = adapter.i2c_infos[0] if bus == "i2c" else adapter.spi_infos[0]
    expected = info.clock_hz + (1 if bus == "i2c" else -1)
    with pytest.raises(UnsupportedOperationError):
        adapter.send(0, command, b"\x10", 1, target=target, clock_hz=expected)
    assert not adapter.commands


@pytest.mark.parametrize(
    "command,target,options",
    [
        (0x20, 0x50, {"fill": True}),
        (0x20, 0x50, {"settings": object()}),
        (0x40, 0, {"read_probe": True}),
    ],
)
def test_stream_send_rejects_inapplicable_options_before_output(command, target, options):
    adapter, _, _ = _stream_adapter("i2c")
    with pytest.raises(ValueError):
        adapter.send(0, command, b"\x10", 1, target=target, **options)
    assert not adapter.commands


@pytest.mark.parametrize("bus", ["i2c", "spi"])
@pytest.mark.parametrize("status", [0x14, 0])
def test_stream_send_preserves_peer_failure_and_rejects_incomplete_success(bus, status):
    adapter, command, target = _stream_adapter(bus)
    written = 2 if bus == "i2c" else 1

    def write_report(report):
        request = StreamHeader.decode(report[4 : 4 + report[3]])
        adapter.commands.append(request.cmd)
        response = StreamHeader(
            request.seq, request.cmd, status, written, 1, request.target
        ).encode()
        adapter.responses.extend(fragment_message(report[0], response + b"\xab", 64))
        return len(report)

    adapter._write_report = write_report
    with pytest.raises(DeviceError if status else TransportError) as caught:
        adapter.send(0, command, b"\x10\x11", 2, target=target)
    if status:
        assert caught.value.status == 0x14
        assert caught.value.write_count == written
        assert caught.value.read_data == b"\xab"
    assert adapter.commands == [command]


@pytest.mark.parametrize("bus", ["i2c", "spi"])
def test_stream_send_retains_unknown_write_progress_without_retry(bus):
    adapter, command, target = _stream_adapter(bus)

    def write_report(report):
        request = StreamHeader.decode(report[4 : 4 + report[3]])
        adapter.commands.append(request.cmd)
        response = StreamHeader(request.seq, request.cmd, 0x14, 0xFFFF, 0, request.target).encode()
        adapter.responses.extend(fragment_message(report[0], response, 64))
        return len(report)

    adapter._write_report = write_report
    with pytest.raises(DeviceError) as caught:
        adapter.send(0, command, b"\x10\x11", 2, target=target)
    assert caught.value.write_count == 0xFFFF
    assert caught.value.read_data == b""
    assert adapter.commands == [command]


@pytest.mark.parametrize(
    "command,target,write,read_length",
    [
        (0x22, 0, b"", 0),
        (0x42, 0, b"", 0),
        (0x21, 0, b"\x01", 0),
        (0x43, 0, b"\x01", 0),
        (True, 0, b"\x10", 1),
        (0x20, 0x4050, b"\x10", 1),
        (0x20, True, b"\x10", 1),
        (0x40, 0x2000, b"\x10", 1),
        (0x20, 0x50, bytearray(b"\x10"), 1),
        (0x20, 0x50, b"\x10", -1),
    ],
)
def test_stream_send_rejects_invalid_requests_and_implicit_controls(
    command, target, write, read_length
):
    adapter, _, _ = _stream_adapter("i2c")
    with pytest.raises(ValueError):
        adapter.send(0, command, write, read_length, target=target)
    assert not adapter.commands


def test_typed_feature_reads_decode_identity_status_and_channel_info():
    handle = ReportHandle()
    assert handle.get_device_info() == handle.identity
    assert handle._read_system_status().name == "REBOOTING"
    assert handle.get_i2c_info(0).clock_hz == 100_000
    assert handle.get_spi_info(0).clock_hz == 1_000_000


def test_identity_routes_advertised_feature_and_data_reports():
    handle = ReportHandle()
    assert handle._read_adapter_feature()[0] == 0x01
    assert handle._read_i2c_channel_feature(0, diagnostic=True)[0] == 0x20
    assert handle._read_spi_channel_feature(0)[0] == 0x40
    assert handle.reads == [(0x01, False), (0x20, True), (0x40, False)]
    with pytest.raises(NotFoundError):
        handle._read_i2c_channel_feature(handle.identity.i2c_count)


@pytest.mark.parametrize("command", [0x00, 0x7F])
def test_invalid_adapter_feature_commands_are_rejected_before_writing(command):
    handle = ReportHandle()
    payload = bytes((command,)) + bytes(62)
    with pytest.raises(ValueError, match="System Reset"):
        handle._write_adapter_feature(payload)
    assert handle.writes == []


def test_valid_adapter_feature_command_still_requires_reset_authorization():
    handle = ReportHandle()
    payload = b"\x01" + bytes(62)
    with pytest.raises(ValueError, match="authorization"):
        handle._write_adapter_feature(payload)
    assert handle.writes == []


@pytest.mark.parametrize("payload", [bytearray(63), b"short"])
def test_invalid_adapter_feature_payload_sends_nothing(payload):
    handle = ReportHandle()
    with pytest.raises(ValueError, match="63 bytes"):
        handle._write_adapter_feature(payload)
    assert handle.writes == []


@pytest.mark.parametrize("counts", [(17, 1), (0, 0), (True, 1)])
def test_invalid_identity_cannot_define_report_mapping(counts):
    identity = replace(
        DeviceIdentity.from_report(identity_report()), i2c_count=counts[0], spi_count=counts[1]
    )
    with pytest.raises(ValueError, match="Identity"):
        ReportHandle(identity)


@pytest.mark.parametrize("kind", ["identity", "i2c", "spi"])
def test_typed_reads_fence_changed_sessions_without_adopting_them(kind):
    handle = ReportHandle()
    report_id, offset = {"identity": (0x01, 6), "i2c": (0x20, 4), "spi": (0x40, 4)}[kind]
    report = bytearray(handle.reports[report_id])
    report[offset : offset + 2] = (handle.identity.session_id + 1).to_bytes(2, "little")
    handle.reports[report_id] = bytes(report)
    read = {
        "identity": handle.get_device_info,
        "i2c": lambda: handle.get_i2c_info(0),
        "spi": lambda: handle.get_spi_info(0),
    }[kind]
    with pytest.raises(SessionMismatchError) as caught:
        read()
    assert handle.failure is caught.value
    assert handle.identity.session_id == DeviceIdentity.from_report(identity_report()).session_id
    assert handle.writes == []


def test_typed_info_reads_are_fresh_and_do_not_scan_other_channels():
    handle = ReportHandle()
    assert handle.get_i2c_info(0).clock_hz == 100_000
    report = bytearray(handle.reports[0x20])
    report[8:12] = (400_000).to_bytes(4, "little")
    handle.reports[0x20] = bytes(report)
    assert handle.get_i2c_info(0).clock_hz == 400_000
    assert handle.reads == [(0x20, False), (0x20, False)]


def test_invalid_identity_decode_fences_the_handle_and_preserves_the_error():
    handle = ReportHandle()
    report = bytearray(handle.reports[0x01])
    report[1] = 0
    handle.reports[0x01] = bytes(report)
    with pytest.raises(ValueError, match="signature") as caught:
        handle.get_device_info()
    assert isinstance(handle.failure, SessionMismatchError)
    assert handle.failure.__cause__ is caught.value
    assert handle.writes == []


@pytest.mark.parametrize("bus", ["i2c", "spi"])
def test_opened_handle_provides_protocol_channels_and_correlated_transfers(bus):
    identity = DeviceIdentity.from_report(identity_report())
    if bus == "i2c":
        from openhidbus.ohbp.i2c_info import I2cInfo

        info = replace(I2cInfo.from_report(identity, 0, i2c_info_report()), state=0)
        adapter = ReportAdapter(i2c_info=info)
        assert adapter.i2c_write_read(0, 0x50, b"\x10", 1) == b"\x00"
        channel = adapter._i2c_channel(0)
    else:
        from openhidbus.ohbp.spi_info import SpiInfo

        info = replace(SpiInfo.from_report(identity, 0, spi_info_report()), state=0, settings=0)
        adapter = ReportAdapter(spi_info=info)
        adapter.spi_setup(0, info.capabilities.cs_high, no_external_selects=True)
        channel = adapter._spi_channel(0)
        result = adapter.spi_transfer(0, 0, b"\x10", 1)
        assert result.data == b"\xa5"
    assert type(channel).__module__ == f"openhidbus.ohbp.{bus}_channel"
    channel.close()


def test_handle_spi_open_requires_board_safety_before_reading_info():
    handle = ReportHandle()
    with pytest.raises(UnsupportedOperationError, match="no-external-selects"):
        handle.spi_setup(0, 0)
    assert handle.reads == handle.writes == []


def test_i2c_operations_and_wrappers_share_binding_but_read_fresh_info():
    from openhidbus.i2c import SMBus
    from openhidbus.ohbp.i2c_info import I2cInfo

    adapter = ReportAdapter(
        i2c_info=replace(
            I2cInfo.from_report(
                DeviceIdentity.from_report(identity_report()), 0, i2c_info_report()
            ),
            state=0,
        )
    )
    assert adapter.i2c_write(0, 0x50, b"\x10") == 1
    engine = adapter._i2c_channel(0)
    reads = len(adapter.feature_reads)
    with SMBus(0, adapter=adapter) as wrapper:
        assert wrapper.read_byte_data(0x50, 0x10) == 0
    assert adapter.i2c_read(0, 0x50, 1) == b"\x00"
    assert adapter._i2c_channel(0) is engine
    assert len(adapter.feature_reads) >= reads + 2
    assert adapter.commands[-3:] == [0x20, 0x20, 0x20]


def test_spi_operations_and_wrappers_share_bound_engine_and_keep_it_open():
    from openhidbus.ohbp.spi_info import SpiInfo
    from openhidbus.spi import SpiDev

    info = replace(
        SpiInfo.from_report(DeviceIdentity.from_report(identity_report()), 0, spi_info_report()),
        state=0,
        settings=0,
    )
    adapter = ReportAdapter(spi_info=info)
    adapter.spi_setup(0, info.capabilities.cs_high, no_external_selects=True)
    engine = adapter._spi_channel(0)
    assert adapter.spi_read(0, 0, 1) == b"\xa5"
    with SpiDev(0, 0, adapter=adapter) as wrapper:
        assert wrapper.xfer2([0x10]) == [0xA5]
    adapter.spi_write(0, 0, b"\x20")
    assert adapter._spi_channel(0) is engine
    assert adapter.commands[-3:] == [0x40, 0x40, 0x40]


def test_spi_setup_cannot_replace_board_safety_and_transfer_requires_setup():
    from openhidbus.ohbp.spi_info import SpiInfo

    info = replace(
        SpiInfo.from_report(DeviceIdentity.from_report(identity_report()), 0, spi_info_report()),
        state=0,
        settings=0,
    )
    adapter = ReportAdapter(spi_info=info)
    with pytest.raises(UnsupportedOperationError, match="spi_setup"):
        adapter.spi_transfer(0, 0, b"\x10", 1)
    adapter.spi_setup(0, info.capabilities.cs_high, no_external_selects=True)
    adapter.spi_setup(0, info.capabilities.cs_high, no_external_selects=True)
    with pytest.raises(UnsupportedOperationError, match="already bound"):
        adapter.spi_setup(0, info.capabilities.cs_high ^ 1, no_external_selects=True)
    assert adapter.commands == []


def test_info_statistics_are_fresh_named_peer_counters():
    handle = ReportHandle()
    assert handle.get_i2c_info(0).statistics.transactions == 3
    report = bytearray(handle.reports[0x20])
    report[24:28] = (0x12345678).to_bytes(4, "little")
    handle.reports[0x20] = bytes(report)
    assert handle.get_i2c_info(0).statistics.transactions == 0x12345678
    assert handle.get_spi_info(0).statistics.faults == 5


@pytest.mark.parametrize("half_duplex", [False, True])
@pytest.mark.parametrize("stream", [False, True])
def test_spi_transfer_preserves_duplex_mode_and_fill_in_one_wire_transaction(half_duplex, stream):
    from openhidbus.ohbp._stream import StreamHeader
    from openhidbus.ohbp.spi_info import SpiInfo

    info = replace(
        SpiInfo.from_report(DeviceIdentity.from_report(identity_report()), 0, spi_info_report()),
        state=0,
        settings=0,
    )
    adapter = ReportAdapter(spi_info=info)
    adapter.spi_setup(0, info.capabilities.cs_high, no_external_selects=True)
    reports = []
    write = adapter._write_report

    def capture(report):
        reports.append(report)
        return write(report)

    adapter._write_report = capture
    target = 2 << 8 | int(bool(info.capabilities.cs_high & 1)) << 11 | int(half_duplex) << 12
    if stream:
        assert adapter.send(0, 0x40, b"\x10", 1, target=target, fill=0x5A) == b"\xa5"
    else:
        result = adapter.spi_transfer(0, 0, b"\x10", 1, mode=2, fill=0x5A, half_duplex=half_duplex)
        assert result.data == b"\xa5"
    assert adapter.commands == [0x40]
    assert len(reports) == 1
    message = reports[0][4 : 4 + reports[0][3]]
    header = StreamHeader.decode(message)
    assert header.write_count == header.read_count == 1
    assert header.target == target
    assert message[10:] == b"\x5a\x10"
