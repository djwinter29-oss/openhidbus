import pytest

from openhidbus import (
    CompletionUnknownError,
    DeviceError,
    I2cMessage,
    I2cTransferResult,
    SMBusBlockLengthError,
    SMBus,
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


def test_i2c_rdwr_preserves_combined_transaction_and_populates_read():
    channel = FakeI2cChannel()
    write = I2cMessage.write(0x50, [0x10])
    read = I2cMessage.read(0x50, 2)
    with SMBus(channel) as bus:
        bus.i2c_rdwr(write, read)
    assert channel.calls == [(0x50, b"\x10", 2)]
    assert list(read) == [0, 1]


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
