import asyncio
from concurrent.futures import CancelledError

import pytest

from openhidbus import (
    CompletionUnknownError,
    DeviceError,
    I2cMessage,
    I2cTransferResult,
    SessionMismatchError,
    SMBusBlockLengthError,
    SMBus,
    TransportError,
    UnsupportedOperationError,
    i2c_msg,
)

from tests.i2c.fakes import FakeI2cChannel


def test_smbus_register_operations_are_single_transactions():
    channel = FakeI2cChannel()
    with SMBus(channel) as bus:
        assert bus.read_byte_data(0x50, 0x10) == 0
        assert bus.read_word_data(0x50, 0x11) == 0x0100
        bus.write_word_data(0x50, 0x12, 0xABCD)
        assert bus.read_i2c_block_data(0x50, 0x13, 3) == [0, 1, 2]
        bus.write_i2c_block_data(0x50, 0x14, [1, 2])
    assert channel.calls == [
        (0x50, b"\x10", 1),
        (0x50, b"\x11", 2),
        (0x50, b"\x12\xcd\xab", 0),
        (0x50, b"\x13", 3),
        (0x50, b"\x14\x01\x02", 0),
    ]
    assert channel.closed == 1


def test_raw_operations_and_probe_preserve_boundaries():
    channel = FakeI2cChannel()
    with SMBus(channel) as bus:
        assert bus.read(0x50, 2) == b"\x00\x01"
        bus.write(0x50, b"\x01\x02")
        assert bus.write_read(0x50, b"\x03", 2) == b"\x00\x01"
        bus.write_quick(0x50)
    assert channel.calls == [
        (0x50, b"", 2),
        (0x50, b"\x01\x02", 0),
        (0x50, b"\x03", 2),
        (0x50, b"", 0),
    ]


def test_smbus_variable_block_read_and_read_quick_use_v1_features():
    channel = FakeI2cChannel(
        count_prefixed_read=True, read_direction_probe=True
    )
    with SMBus(channel) as bus:
        assert bus.read_block_data(0x50, 0x10) == [0x10, 0x20, 0x30]
        assert bus.read_quick(0x50) is None
    assert channel.calls == [
        ("counted", 0x50, b"\x10", 32),
        ("read_probe", 0x50),
    ]


def test_smbus_block_read_keeps_successful_oversize_result_on_error():
    channel = FakeI2cChannel(count_prefixed_read=True, max_read=34)
    channel.counted_response = I2cTransferResult(
        0, 1, bytes([33]) + bytes(range(33))
    )
    with SMBus(channel) as bus:
        with pytest.raises(SMBusBlockLengthError) as exc:
            bus.read_block_data(0x50, 0x10)
    assert exc.value.count == 33
    assert exc.value.data == bytes(range(33))
    assert channel.invalidated == 0


@pytest.mark.parametrize("status", [0, 0x13])
def test_counted_response_exceeding_channel_limit_invalidates(status):
    channel = FakeI2cChannel(count_prefixed_read=True, max_read=8)
    channel.counted_response = I2cTransferResult(
        status, 1, b"\x09" + b"abcdefghi"
    )
    with SMBus(channel) as bus:
        with pytest.raises(CompletionUnknownError):
            bus.read_block_data(0x50, 0x10)
        with pytest.raises(CompletionUnknownError):
            bus.read_block_data(0x50, 0x10)
    assert len(channel.calls) == 1
    assert channel.invalidated == 1


@pytest.mark.parametrize(
    "operation,capabilities",
    [
        (lambda bus: bus.read_block_data(0x50, 0x10), {}),
        (lambda bus: bus.read_quick(0x50), {}),
        (
            lambda bus: bus.read_block_data(0x50, 0x10),
            {"count_prefixed_read": True, "write_read": False},
        ),
    ],
)
def test_optional_smbus_operations_check_capabilities_before_io(
    operation, capabilities
):
    channel = FakeI2cChannel(**capabilities)
    with SMBus(channel) as bus:
        with pytest.raises(UnsupportedOperationError):
            operation(bus)
    assert channel.calls == []


def test_advertised_operation_missing_from_channel_fails_explicitly():
    channel = FakeI2cChannel(count_prefixed_read=True)
    channel.transfer_counted = None
    with SMBus(channel) as bus:
        with pytest.raises(UnsupportedOperationError):
            bus.read_block_data(0x50, 0x10)
    assert channel.calls == []


def test_smbus_count_error_is_a_peer_error_and_preserves_count():
    channel = FakeI2cChannel(count_prefixed_read=True)
    channel.counted_response = I2cTransferResult(0x16, 1, b"\x00")
    with SMBus(channel) as bus:
        with pytest.raises(DeviceError) as exc:
            bus.read_block_data(0x50, 0x10)
    assert (exc.value.status, exc.value.write_count, exc.value.read_data) == (
        0x16, 1, b"\x00"
    )
    assert channel.invalidated == 0


def test_invalid_or_unsupported_requests_never_touch_bus():
    channel = FakeI2cChannel(write_read=False, probe=False)
    with SMBus(channel) as bus:
        for operation, error in [
            (lambda: bus.read(0x07, 1), ValueError),
            (lambda: bus.read(0x50, 0), ValueError),
            (lambda: bus.read(0x50, 33), ValueError),
            (lambda: bus.write(0x50, b""), ValueError),
            (lambda: bus.write(0x50, b"x" * 33), ValueError),
            (lambda: bus.write_byte(0x50, 256), ValueError),
            (lambda: bus.write_byte(0x50, 1, force=True), UnsupportedOperationError),
            (lambda: bus.write_quick(0x50), UnsupportedOperationError),
            (lambda: bus.read_byte_data(0x50, 0), UnsupportedOperationError),
            (lambda: bus.write_i2c_block_data(0x50, 0, []), ValueError),
        ]:
            with pytest.raises(error):
                operation()
    assert channel.calls == []


@pytest.mark.parametrize("response", [b"", b"\x01\x02", CompletionUnknownError("timeout"), OSError("disconnected")])
def test_uncertain_or_invalid_response_is_not_retried_and_invalidates_handle(response):
    channel = FakeI2cChannel()
    channel.response = response
    with SMBus(channel) as bus:
        with pytest.raises(CompletionUnknownError):
            bus.read_byte(0x50)
        with pytest.raises(CompletionUnknownError):
            bus.read_byte(0x50)
    assert len(channel.calls) == 1
    assert channel.closed == 1
    assert channel.invalidated == 1


@pytest.mark.parametrize("operation", ["transfer", "counted", "probe"])
def test_plain_transport_error_after_i2c_call_means_unknown_completion(operation):
    channel = FakeI2cChannel(count_prefixed_read=True, read_direction_probe=True)
    failure = TransportError("invalid response")
    if operation == "transfer":
        channel.response = failure
    elif operation == "counted":
        channel.counted_response = failure
    else:
        channel.read_probe_response = failure

    def perform(bus):
        if operation == "transfer":
            return bus.read_byte(0x50)
        if operation == "counted":
            return bus.read_block_data(0x50, 0x10)
        return bus.read_quick(0x50)

    with SMBus(channel) as bus:
        with pytest.raises(CompletionUnknownError) as caught:
            perform(bus)
        with pytest.raises(CompletionUnknownError, match="cannot be reused"):
            perform(bus)
    assert caught.value.__cause__ is failure
    assert channel.invalidated == 1
    assert len(channel.calls) == 1


@pytest.mark.parametrize("operation", ["transfer", "counted", "probe"])
def test_session_mismatch_preserves_type_and_affected_channels(operation):
    channel = FakeI2cChannel(count_prefixed_read=True, read_direction_probe=True)
    failure = SessionMismatchError("session changed")
    failure.affected_report_ids = (0x41,)
    operations = {
        "transfer": lambda bus: bus.read_byte(0x50),
        "counted": lambda bus: bus.read_block_data(0x50, 0x10),
        "probe": lambda bus: bus.read_quick(0x50),
    }
    perform = operations[operation]
    if operation == "transfer":
        channel.response = failure
    elif operation == "counted":
        channel.counted_response = failure
    else:
        channel.read_probe_response = failure
    with SMBus(channel) as bus:
        with pytest.raises(SessionMismatchError) as caught:
            perform(bus)
        assert caught.value is failure
        assert caught.value.affected_report_ids == (0x41,)
        with pytest.raises(CompletionUnknownError):
            perform(bus)
    assert channel.invalidated == 1
    assert len(channel.calls) == 1


@pytest.mark.parametrize("operation", ["transfer", "counted", "probe"])
@pytest.mark.parametrize("failure_type", [RuntimeError, ValueError])
def test_unexpected_i2c_failure_invalidates_and_preserves_cause(operation, failure_type):
    channel = FakeI2cChannel(count_prefixed_read=True, read_direction_probe=True)
    failure = failure_type("unexpected channel failure")
    if operation == "transfer":
        channel.response = failure
    elif operation == "counted":
        channel.counted_response = failure
    else:
        channel.read_probe_response = failure

    def perform(bus):
        if operation == "transfer":
            return bus.read_byte(0x50)
        if operation == "counted":
            return bus.read_block_data(0x50, 0x10)
        return bus.read_quick(0x50)

    with SMBus(channel) as bus:
        with pytest.raises(CompletionUnknownError) as caught:
            perform(bus)
        with pytest.raises(CompletionUnknownError, match="cannot be reused"):
            perform(bus)
    assert caught.value.__cause__ is failure
    assert channel.invalidated == 1
    assert len(channel.calls) == 1


@pytest.mark.parametrize("failure", [
    DeviceError(0x10, 0),
    UnsupportedOperationError("not supported"),
])
def test_known_i2c_failure_keeps_type_and_does_not_invalidate(failure):
    channel = FakeI2cChannel()
    channel.response = failure
    with SMBus(channel) as bus:
        with pytest.raises(type(failure)) as caught:
            bus.read_byte(0x50)
    assert caught.value is failure
    assert channel.invalidated == 0


def test_i2c_internal_status_preserves_progress_and_reports_unknown_outcome():
    channel = FakeI2cChannel(count_prefixed_read=True)
    channel.counted_response = I2cTransferResult(0x15, 1, b"\x00")
    with SMBus(channel) as bus:
        with pytest.raises(DeviceError, match="outcome unknown") as caught:
            bus.read_block_data(0x50, 0x10)
    assert (caught.value.status, caught.value.write_count, caught.value.read_data) == (
        0x15, 1, b"\x00"
    )
    assert len(channel.calls) == 1


@pytest.mark.parametrize("operation", ["transfer", "counted", "probe"])
@pytest.mark.parametrize(
    "interruption_type", [KeyboardInterrupt, asyncio.CancelledError, CancelledError]
)
def test_interrupted_i2c_call_invalidates_and_blocks_reuse(
    monkeypatch, operation, interruption_type
):
    channel = FakeI2cChannel(count_prefixed_read=True, read_direction_probe=True)
    failure = interruption_type()
    calls = []

    def interrupt(*args):
        calls.append(args)
        raise failure

    method = {"transfer": "transfer", "counted": "transfer_counted", "probe": "probe_read"}[operation]
    monkeypatch.setattr(channel, method, interrupt)

    def perform(bus):
        if operation == "transfer":
            return bus.read_byte(0x50)
        if operation == "counted":
            return bus.read_block_data(0x50, 0x10)
        return bus.read_quick(0x50)

    with SMBus(channel) as bus:
        with pytest.raises(interruption_type) as caught:
            perform(bus)
        assert channel.invalidated == 1
        with pytest.raises(CompletionUnknownError, match="cannot be reused"):
            perform(bus)
    assert caught.value is failure
    assert channel.invalidated == 1
    assert len(calls) == 1


def test_interrupted_i2c_call_preserves_invalidation_failure(monkeypatch, caplog):
    channel = FakeI2cChannel()
    interruption = KeyboardInterrupt()
    invalidation_error = OSError("invalidation failed")

    def interrupt(*args):
        raise interruption

    def fail_invalidate():
        raise invalidation_error

    monkeypatch.setattr(channel, "transfer", interrupt)
    monkeypatch.setattr(channel, "invalidate", fail_invalidate)
    with SMBus(channel) as bus:
        with pytest.raises(KeyboardInterrupt) as caught:
            bus.read_byte(0x50)
        with pytest.raises(CompletionUnknownError, match="cannot be reused"):
            bus.read_byte(0x50)
    assert caught.value is interruption
    assert caught.value.cleanup_errors == (invalidation_error,)
    assert "completion is unknown" in caplog.text


@pytest.mark.parametrize("failure", [TransportError("invalid response"), RuntimeError("unexpected")])
def test_wrapped_channel_error_retains_prior_cleanup_failures(monkeypatch, failure):
    channel = FakeI2cChannel()
    prior = OSError("earlier cleanup failed")
    failure.cleanup_errors = (prior,)
    channel.response = failure
    invalidation_error = OSError("invalidation failed")

    def fail_invalidate():
        raise invalidation_error

    monkeypatch.setattr(channel, "invalidate", fail_invalidate)
    with SMBus(channel) as bus:
        with pytest.raises(CompletionUnknownError) as caught:
            bus.read_byte(0x50)
    assert caught.value.__cause__ is failure
    assert caught.value.cleanup_errors == (prior, invalidation_error)


def test_close_is_idempotent_even_after_error():
    channel = FakeI2cChannel()
    bus = SMBus(channel)
    with pytest.raises(ValueError):
        with bus:
            bus.read(0x50, 0)
    bus.close()
    assert channel.closed == 1
    with pytest.raises(ValueError, match="closed"):
        bus.read_byte(0x50)


def test_cleanup_failure_preserves_unknown_completion_and_original_cause(monkeypatch):
    channel = FakeI2cChannel()
    failure = OSError("read failed")
    cleanup = OSError("close failed")
    channel.response = failure

    def fail_close():
        raise cleanup

    monkeypatch.setattr(channel, "close", fail_close)
    with pytest.raises(CompletionUnknownError) as caught:
        with SMBus(channel) as bus:
            bus.read_byte(0x50)
    assert caught.value.__cause__ is failure
    assert caught.value.cleanup_errors == (cleanup,)
    assert len(channel.calls) == 1


@pytest.mark.parametrize("special", [False, True])
@pytest.mark.parametrize("kind", ["oserror", "unknown", "mismatch", "invalid"])
def test_invalidation_failure_preserves_i2c_error_and_blocks_reuse(
    monkeypatch, caplog, special, kind
):
    channel = FakeI2cChannel(count_prefixed_read=True)
    failure = {
        "oserror": OSError("lost"),
        "unknown": CompletionUnknownError("timeout"),
        "mismatch": SessionMismatchError("session changed"),
        "invalid": b"",
    }[kind]
    if isinstance(failure, SessionMismatchError):
        failure.affected_report_ids = (0x41,)
    if special:
        channel.counted_response = failure
    else:
        channel.response = failure

    def operation(bus):
        if special:
            return bus.read_block_data(0x50, 0x10)
        return bus.read_byte(0x50)

    invalidate_error = OSError("sensitive failure detail")

    def fail_invalidate():
        raise invalidate_error

    monkeypatch.setattr(channel, "invalidate", fail_invalidate)
    with SMBus(channel) as bus:
        expected = SessionMismatchError if isinstance(failure, SessionMismatchError) else CompletionUnknownError
        with pytest.raises(expected) as caught:
            operation(bus)
        with pytest.raises(CompletionUnknownError, match="cannot be reused"):
            operation(bus)
    assert caught.value.cleanup_errors == (invalidate_error,)
    if isinstance(failure, (CompletionUnknownError, SessionMismatchError)):
        assert caught.value is failure
        if isinstance(failure, SessionMismatchError):
            assert caught.value.affected_report_ids == (0x41,)
    elif isinstance(failure, OSError):
        assert caught.value.__cause__ is failure
    assert "Channel invalidation failed" in caplog.text
    assert "sensitive failure detail" not in caplog.text
    assert len(channel.calls) == 1


def test_close_failure_without_primary_error_is_raised(monkeypatch):
    channel = FakeI2cChannel()
    failure = OSError("close failed")

    def fail_close():
        raise failure

    monkeypatch.setattr(channel, "close", fail_close)
    with pytest.raises(OSError) as caught:
        with SMBus(channel):
            pass
    assert caught.value is failure


def test_invalidation_and_close_failures_are_both_preserved(monkeypatch):
    channel = FakeI2cChannel()
    failure = CompletionUnknownError("timeout")
    channel.response = failure
    invalidation_error = OSError("invalidation failed")
    close_error = OSError("close failed")

    def fail_invalidate():
        raise invalidation_error

    def fail_close():
        raise close_error

    monkeypatch.setattr(channel, "invalidate", fail_invalidate)
    monkeypatch.setattr(channel, "close", fail_close)
    with pytest.raises(CompletionUnknownError) as caught:
        with SMBus(channel) as bus:
            bus.read_byte(0x50)
    assert caught.value is failure
    assert caught.value.cleanup_errors == (invalidation_error, close_error)
    assert len(channel.calls) == 1


def test_i2c_rdwr_preserves_combined_transaction_and_populates_read():
    channel = FakeI2cChannel()
    write = I2cMessage.write(0x50, [0x10])
    read = I2cMessage.read(0x50, 2)
    with SMBus(channel) as bus:
        bus.i2c_rdwr(write, read)
    assert channel.calls == [(0x50, b"\x10", 2)]
    assert list(read) == [0, 1]


@pytest.mark.parametrize(
    "data,reading",
    [
        (b"\x10", "false"),
        (b"\x10", 0),
        ([0x10], False),
        (bytearray(b"\x10"), False),
        (b"", False),
        (b"\x00" * 1013, True),
    ],
)
def test_direct_i2c_message_rejects_invalid_input_before_io(data, reading):
    channel = FakeI2cChannel()
    with SMBus(channel) as bus:
        with pytest.raises(ValueError):
            message = I2cMessage(0x50, data, reading=reading)
            bus.i2c_rdwr(message)
    assert channel.calls == []


def test_direct_i2c_message_validates_length_at_construction():
    assert len(bytes(I2cMessage(0x50, b"\x00" * 1012, reading=True))) == 1012
    with pytest.raises(ValueError):
        I2cMessage(0x50, b"\x00" * 1013, reading=True)


def test_direct_i2c_message_supports_valid_read_and_write():
    channel = FakeI2cChannel()
    with SMBus(channel) as bus:
        bus.i2c_rdwr(I2cMessage(0x50, b"\x10", reading=False))
        read = I2cMessage(0x50, b"\x00\x00", reading=True)
        bus.i2c_rdwr(read)
    assert channel.calls == [(0x50, b"\x10", 0), (0x50, b"", 2)]
    assert bytes(read) == b"\x00\x01"


def test_i2c_rdwr_rejects_unrepresentable_sequences_without_io():
    channel = FakeI2cChannel()
    write = I2cMessage.write(0x50, [1])
    other = I2cMessage.read(0x51, 2)
    with SMBus(channel) as bus:
        for messages in [(), (write, write), (other, write), (write, other)]:
            with pytest.raises(UnsupportedOperationError):
                bus.i2c_rdwr(*messages)
    assert channel.calls == []


def test_i2c_rdwr_keeps_read_buffer_on_failure():
    channel = FakeI2cChannel()
    channel.response = CompletionUnknownError("timeout")
    read = I2cMessage.read(0x50, 2)
    with SMBus(channel) as bus:
        with pytest.raises(CompletionUnknownError):
            bus.i2c_rdwr(read)
    assert bytes(read) == b"\x00\x00"


@pytest.mark.parametrize("operation", [
    lambda bus: bus.open(1),
    lambda bus: bus.process_call(0x50, 0x10, 0x1234),
    lambda bus: bus.write_block_data(0x50, 0x10, [1, 2]),
    lambda bus: bus.block_process_call(0x50, 0x10, [1, 2]),
    lambda bus: bus.enable_pec(),
    lambda bus: bus.enable_pec(False),
    lambda bus: bus.pec,
    lambda bus: setattr(bus, "pec", True),
    lambda bus: setattr(bus, "pec", False),
    lambda bus: bus.funcs,
])
def test_unimplemented_smbus_entry_points_fail_without_io_or_closing(operation):
    channel = FakeI2cChannel()
    with SMBus(channel) as bus:
        with pytest.raises(UnsupportedOperationError):
            operation(bus)
        assert channel.calls == []
        assert channel.closed == 0
        assert bus.read_byte(0x50) == 0
    assert len(channel.calls) == 1


def test_unimplemented_operations_are_not_implemented_errors():
    channel = FakeI2cChannel()
    with SMBus(channel) as bus:
        with pytest.raises(NotImplementedError):
            bus.process_call(0x50, 0x10, 0x1234)


def test_unbound_smbus_and_logical_selectors_fail_explicitly():
    with SMBus() as bus:
        with pytest.raises(UnsupportedOperationError, match="route"):
            bus.open(1)
        with pytest.raises(UnsupportedOperationError, match="route"):
            bus.read_byte(0x50)
    bus.close()
    with pytest.raises(ValueError, match="closed"):
        bus.read_byte(0x50)
    for selector in (1, "/logical/i2c"):
        with pytest.raises(UnsupportedOperationError, match="route"):
            SMBus(selector)
        with pytest.raises(UnsupportedOperationError, match="route"):
            SMBus(bus=selector)
    with pytest.raises(UnsupportedOperationError, match="force"):
        SMBus(force=True)


def test_i2c_msg_alias_accepts_both_write_keyword_names():
    assert i2c_msg is I2cMessage
    assert bytes(i2c_msg.write(0x50, buf=[1, 2])) == b"\x01\x02"
    assert bytes(i2c_msg.write(0x50, data=[3])) == b"\x03"
    for kwargs in ({}, {"data": [1], "buf": [2]}):
        with pytest.raises(TypeError):
            i2c_msg.write(0x50, **kwargs)
