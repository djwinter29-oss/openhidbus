# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""SMBus-style operations over a prepared I²C channel."""

import sys
from collections.abc import Callable, Sequence
from enum import IntFlag
from typing import TYPE_CHECKING, NoReturn

from openhidbus.errors import (
    CompletionUnknownError,
    DeviceError,
    SMBusBlockLengthError,
    UnsupportedOperationError,
    _check_limit,
    _cleanup_preserving_error,
    _run_channel_operation,
)
from openhidbus.i2c.message import I2cMessage
from openhidbus.i2c.validation import _byte, _length
from openhidbus.ohbp.i2c_address import _address
from openhidbus.ohbp.i2c_channel import I2cChannel
from openhidbus.ohbp.i2c_commands import I2cTransferResult

if TYPE_CHECKING:
    from openhidbus.ohbp import AdapterHandle


def _bus_number(bus: int | str) -> int:
    if isinstance(bus, str) and bus.startswith("/dev/i2c-") and bus[9:].isdecimal():
        bus = int(bus[9:])
    if not isinstance(bus, int) or isinstance(bus, bool) or bus < 0:
        raise ValueError("I2C bus must be a channel number or /dev/i2c-N")
    return bus


class _Functionality(IntFlag):
    BLOCK_PROCESS_CALL = 0x00008000
    QUICK = 0x00010000
    READ_BYTE = 0x00020000
    WRITE_BYTE = 0x00040000
    READ_BYTE_DATA = 0x00080000
    WRITE_BYTE_DATA = 0x00100000
    READ_WORD_DATA = 0x00200000
    WRITE_WORD_DATA = 0x00400000
    PROCESS_CALL = 0x00800000
    READ_BLOCK_DATA = 0x01000000
    WRITE_BLOCK_DATA = 0x02000000
    READ_I2C_BLOCK = 0x04000000
    WRITE_I2C_BLOCK = 0x08000000


class SMBus:
    """SMBus-style interface over an I²C channel of an OpenHIDBus adapter.

    ``SMBus(bus)`` or :meth:`open` opens I²C channel ``bus`` of the first
    adapter on the system; pass ``adapter=`` (a selector or an open
    :class:`~openhidbus.ohbp.AdapterHandle`) to select a particular adapter. An
    explicitly supplied channel can also be wrapped. The instance owns the
    explicitly supplied channel, and any adapter it opened, and closes them
    on exit. A supplied adapter retains its private channel engine.
    """

    # Defaults keep close() and finalization safe if __init__ fails early.
    _closed = True
    _channel: "I2cChannel | None" = None
    _adapter: "AdapterHandle | None" = None
    _handle: "AdapterHandle | None" = None
    #: Always ``None``: the adapter has no OS file descriptor for ioctl calls.
    fd: None = None

    def __init__(
        self,
        channel: I2cChannel | int | str | None = None,
        force: bool = False,
        *,
        bus: int | str | None = None,
        adapter: "AdapterHandle | str | None" = None,
        rate_hz: int | None = None,
    ):
        if bus is not None and channel is not None:
            raise ValueError("specify either channel or bus")
        # The adapter has no kernel driver binding to override, so force is
        # accepted and ignored, as with smbus2 on an address without a driver.
        self.force = force
        self._channel: I2cChannel | None = None
        self._adapter: AdapterHandle | None = None
        self._handle: AdapterHandle | None = None
        self._bus = 0
        self._rate_hz = rate_hz
        self._adapter_choice = adapter
        self._closed = False
        selector = bus if bus is not None else channel
        if isinstance(selector, (int, str)):
            self.open(selector)
        elif selector is not None:
            if not callable(getattr(selector, "transfer", None)):
                raise TypeError(f"unexpected I2C bus type {type(selector).__name__}")
            self._channel = selector

    def __del__(self, _finalizing: Callable[[], bool] = sys.is_finalizing) -> None:
        # At interpreter shutdown no close worker can start; the HID owner
        # process exits when this process does.
        if not _finalizing():
            self._close(finalizing=True)

    def __enter__(self) -> "SMBus":
        if self._closed:
            raise ValueError("bus is closed")
        return self

    def __exit__(self, exc_type: object, exc: BaseException | None, traceback: object) -> None:
        _cleanup_preserving_error(self.close, exc)

    def close(self) -> None:
        self._close(finalizing=False)

    def _close(self, *, finalizing: bool) -> None:
        if not self._closed:
            self._closed = True
            channel, adapter = self._channel, self._adapter
            self._channel = self._adapter = None
            try:
                if channel is not None and self._handle is None:
                    channel.close()
            finally:
                self._handle = None
                if adapter is not None:
                    self._release(adapter, finalizing=finalizing)

    def open(self, bus: int | str) -> None:
        """Open I²C channel ``bus`` (or ``/dev/i2c-N``) of the selected adapter."""
        from openhidbus.ohbp._adapter import _facade_adapter, _release_facade_adapter

        number = _bus_number(bus)
        if self._channel is not None:
            raise ValueError("bus is already open")
        adapter, owned = _facade_adapter(self._adapter_choice)
        try:
            channel = adapter._i2c_channel(number)
        except BaseException as exc:
            if owned:
                _cleanup_preserving_error(lambda: _release_facade_adapter(adapter), exc)
            raise
        self._channel = channel
        self._handle = adapter
        self._bus = number
        self._adapter = adapter if owned else None
        self._release = _release_facade_adapter
        self._closed = False

    def _require_channel(self) -> I2cChannel:
        if self._closed:
            raise ValueError("bus is closed")
        if self._channel is None:
            raise ValueError("bus is not open")
        return self._channel

    @property
    def pec(self) -> int:
        """Return 0: PEC is never enabled."""
        return 0

    @pec.setter
    def pec(self, value: bool) -> None:
        self.enable_pec(value)

    @property
    def funcs(self) -> int:
        """Return a conservative Linux-compatible SMBus functionality mask."""
        channel = self._require_channel()
        caps = channel.capabilities
        flags = _Functionality.READ_BYTE | _Functionality.WRITE_BYTE
        if caps.probe:
            flags |= _Functionality.QUICK
        if caps.max_write >= 2:
            flags |= _Functionality.WRITE_BYTE_DATA
        if caps.max_write >= 3:
            flags |= _Functionality.WRITE_WORD_DATA
        if caps.max_write >= 33:
            flags |= _Functionality.WRITE_I2C_BLOCK
        if caps.max_write >= 34:
            flags |= _Functionality.WRITE_BLOCK_DATA
        if caps.write_read:
            flags |= _Functionality.READ_BYTE_DATA
            if caps.max_read >= 2:
                flags |= _Functionality.READ_WORD_DATA
                if caps.max_write >= 3:
                    flags |= _Functionality.PROCESS_CALL
            if caps.max_read >= 32:
                flags |= _Functionality.READ_I2C_BLOCK
            if caps.count_prefixed_read and caps.max_read >= 33:
                flags |= _Functionality.READ_BLOCK_DATA
                if caps.max_write >= 34:
                    flags |= _Functionality.BLOCK_PROCESS_CALL
        return int(flags)

    def enable_pec(self, enable: bool = True) -> None:
        """Raise because the adapter does not advertise PEC, like smbus2."""
        raise UnsupportedOperationError("SMBus PEC is not supported")

    def _transfer(self, address: int, write: bytes, read_length: int) -> bytes:
        channel = self._require_channel()
        _address(address)
        limits = channel.capabilities
        _check_limit("I2C write", len(write), "max_write", limits.max_write)
        _check_limit("I2C read", read_length, "max_read", limits.max_read)
        if not write and not read_length:
            raise ValueError("empty transfer is not a probe")
        if write and read_length and not limits.write_read:
            raise UnsupportedOperationError("combined write-read is not supported")

        def transfer() -> bytes:
            if self._handle is None:
                if self._rate_hz is None:
                    return channel.transfer(address, write, read_length)
                return channel.transfer(address, write, read_length, rate_hz=self._rate_hz)
            if write and read_length:
                return self._handle.i2c_write_read(
                    self._bus, address, write, read_length, rate_hz=self._rate_hz
                )
            if read_length:
                return self._handle.i2c_read(self._bus, address, read_length, rate_hz=self._rate_hz)
            self._handle.i2c_write(self._bus, address, write, rate_hz=self._rate_hz)
            return b""

        result = _run_channel_operation(transfer, channel.invalidate)
        if not isinstance(result, bytes) or len(result) != read_length:
            self._invalidate_after_invalid_response(
                channel, "invalid transfer response; completion is unknown"
            )
        return result

    def _special_transfer(
        self, operation: Callable[[I2cChannel], I2cTransferResult]
    ) -> I2cTransferResult:
        channel = self._require_channel()
        result = _run_channel_operation(lambda: operation(channel), channel.invalidate)
        if (
            not isinstance(result, I2cTransferResult)
            or not isinstance(result.status, int)
            or isinstance(result.status, bool)
            or not 0 <= result.status <= 0xFF
            or not isinstance(result.write_count, int)
            or isinstance(result.write_count, bool)
            or not 0 <= result.write_count <= 0xFFFF
            or not isinstance(result.read_data, bytes)
        ):
            self._invalidate_after_invalid_response(channel, "invalid I2C transfer result")
        return result

    def _invalidate_after_invalid_response(self, channel: I2cChannel, message: str) -> NoReturn:
        error = CompletionUnknownError(message)
        _cleanup_preserving_error(channel.invalidate, error, action="Channel invalidation")
        raise error

    def write_quick(self, i2c_addr: int, force: bool | None = None) -> None:
        channel = self._require_channel()
        _address(i2c_addr)
        if not channel.capabilities.probe:
            raise UnsupportedOperationError("address probe is not supported")
        result = self._special_transfer(
            lambda channel: (
                self._handle.i2c_probe(self._bus, i2c_addr, rate_hz=self._rate_hz)
                if self._handle is not None
                else channel.probe_write(i2c_addr)
            )
        )
        if result.status:
            raise DeviceError(result.status, result.write_count, result.read_data)
        if result.write_count or result.read_data:
            self._invalidate_after_invalid_response(
                channel, "invalid write-direction probe response"
            )

    def read_quick(self, i2c_addr: int, force: bool | None = None) -> None:
        """Perform the explicitly requested OHBP read-direction address probe."""
        channel = self._require_channel()
        _address(i2c_addr)
        if not channel.capabilities.read_direction_probe:
            raise UnsupportedOperationError("read-direction probe is not supported")
        result = self._special_transfer(
            lambda channel: (
                self._handle.i2c_probe(
                    self._bus, i2c_addr, read_direction=True, rate_hz=self._rate_hz
                )
                if self._handle is not None
                else channel.probe_read(i2c_addr)
            )
        )
        if result.status:
            raise DeviceError(result.status, result.write_count, result.read_data)
        if result.write_count or result.read_data:
            self._invalidate_after_invalid_response(
                channel, "invalid read-direction probe response"
            )

    def process_call(
        self, i2c_addr: int, register: int, value: int, force: bool | None = None
    ) -> int:
        """Write a word and read a word in one combined transaction."""
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 0xFFFF:
            raise ValueError("value must be a 16-bit word")
        write = bytes([_byte(register)]) + value.to_bytes(2, "little")
        return int.from_bytes(self._transfer(i2c_addr, write, 2), "little")

    def read_block_data(self, i2c_addr: int, register: int, force: bool | None = None) -> list[int]:
        """Read a variable-length SMBus block using the OHBP Count form."""
        return self._read_counted_block(i2c_addr, bytes([_byte(register)]))

    def _read_counted_block(self, address: int, write: bytes) -> list[int]:
        channel = self._require_channel()
        _address(address)
        capabilities = channel.capabilities
        if not capabilities.count_prefixed_read:
            raise UnsupportedOperationError("count-prefixed reads are not supported")
        if not capabilities.write_read:
            raise UnsupportedOperationError("combined write-read is not supported for block reads")
        _check_limit("I2C block write", len(write), "max_write", capabilities.max_write)
        result = self._special_transfer(
            lambda channel: (
                self._handle.i2c_transfer_counted(
                    self._bus,
                    address,
                    write,
                    min(256, capabilities.max_read),
                    rate_hz=self._rate_hz,
                )
                if self._handle is not None
                else channel.transfer_counted(address, write, min(256, capabilities.max_read))
            )
        )
        if len(result.read_data) > min(256, capabilities.max_read):
            self._invalidate_after_invalid_response(
                channel, "count-prefixed response exceeds channel limits"
            )
        if result.status:
            raise DeviceError(result.status, result.write_count, result.read_data)
        if (
            result.write_count != len(write)
            or len(result.read_data) < 2
            or result.read_data[0] != len(result.read_data) - 1
        ):
            self._invalidate_after_invalid_response(channel, "invalid count-prefixed read response")
        count = result.read_data[0]
        data = result.read_data[1:]
        if count > 32:
            raise SMBusBlockLengthError(count, data)
        return list(data)

    def write_block_data(
        self, i2c_addr: int, register: int, data: Sequence[int], force: bool | None = None
    ) -> None:
        """Write a command, byte count and data in one transaction."""
        length = _length(len(data), 32)
        write = bytes([_byte(register), length, *(_byte(value) for value in data)])
        self._transfer(i2c_addr, write, 0)

    def block_process_call(
        self, i2c_addr: int, register: int, data: Sequence[int], force: bool | None = None
    ) -> list[int]:
        """Write and read counted blocks in one combined transaction."""
        length = _length(len(data), 32)
        write = bytes([_byte(register), length, *(_byte(value) for value in data)])
        return self._read_counted_block(i2c_addr, write)

    def read_byte(self, i2c_addr: int, force: bool | None = None) -> int:
        return self._transfer(i2c_addr, b"", 1)[0]

    def write_byte(self, i2c_addr: int, value: int, force: bool | None = None) -> None:
        self._transfer(i2c_addr, bytes([_byte(value)]), 0)

    def read_byte_data(self, i2c_addr: int, register: int, force: bool | None = None) -> int:
        return self._transfer(i2c_addr, bytes([_byte(register)]), 1)[0]

    def write_byte_data(
        self, i2c_addr: int, register: int, value: int, force: bool | None = None
    ) -> None:
        self._transfer(i2c_addr, bytes([_byte(register), _byte(value)]), 0)

    def read_word_data(self, i2c_addr: int, register: int, force: bool | None = None) -> int:
        return int.from_bytes(self._transfer(i2c_addr, bytes([_byte(register)]), 2), "little")

    def write_word_data(
        self, i2c_addr: int, register: int, value: int, force: bool | None = None
    ) -> None:
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 0xFFFF:
            raise ValueError("value must be a 16-bit word")
        self._transfer(i2c_addr, bytes([_byte(register)]) + value.to_bytes(2, "little"), 0)

    def read_i2c_block_data(
        self, i2c_addr: int, register: int, length: int, force: bool | None = None
    ) -> list[int]:
        return list(self._transfer(i2c_addr, bytes([_byte(register)]), _length(length, 32)))

    def write_i2c_block_data(
        self, i2c_addr: int, register: int, data: Sequence[int], force: bool | None = None
    ) -> None:
        _length(len(data), 32)
        self._transfer(i2c_addr, bytes([_byte(register), *(_byte(v) for v in data)]), 0)

    def read(self, address: int, length: int) -> bytes:
        """Perform one raw read, without probing or splitting the transfer."""
        return self._transfer(address, b"", _length(length))

    def write(self, address: int, data: bytes) -> None:
        """Perform one raw write."""
        if not isinstance(data, bytes) or not data:
            raise ValueError("write data must be nonempty bytes")
        self._transfer(address, data, 0)

    def write_read(self, address: int, data: bytes, length: int) -> bytes:
        """Perform one atomic write followed by repeated START and read."""
        if not isinstance(data, bytes) or not data:
            raise ValueError("write data must be nonempty bytes")
        return self._transfer(address, data, _length(length))

    def i2c_rdwr(self, *messages: I2cMessage) -> None:
        """Submit one read, one write, or one combined write/read transaction."""
        if not all(isinstance(message, I2cMessage) for message in messages):
            raise TypeError("i2c_rdwr requires I2cMessage objects")
        if len(messages) == 1:
            message = messages[0]
            if message._reading:
                message._data = self._transfer(message._address, b"", message._length)
            else:
                self._transfer(message._address, bytes(message), 0)
        elif (
            len(messages) == 2
            and not messages[0]._reading
            and messages[1]._reading
            and messages[0]._address == messages[1]._address
        ):
            write, read = messages
            read._data = self._transfer(write._address, bytes(write), read._length)
        else:
            raise UnsupportedOperationError(
                "message sequence cannot be represented as one transaction"
            )
