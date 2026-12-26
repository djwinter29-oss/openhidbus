"""SMBus-style operations over a prepared I²C channel."""

from typing import Sequence

from ..errors import CompletionUnknownError, TransportError, UnsupportedOperationError
from .channel import I2cChannel
from .message import I2cMessage
from .validation import _address, _byte, _force, _length


class SMBus:
    """SMBus-style interface over an explicitly supplied I²C channel.

    This is not a drop-in replacement for the upstream smbus2 package.
    The instance owns the supplied channel and closes it on exit. An unbound
    instance can be created, but logical route selection is not implemented.
    """

    def __init__(
        self, channel: I2cChannel | int | str | None = None, force: bool = False,
        *, bus: int | str | None = None,
    ):
        _force(force)
        if bus is not None and channel is not None:
            raise ValueError("specify either channel or bus")
        self._channel: I2cChannel | None = None
        self._closed = False
        self._failed = False
        selector = bus if bus is not None else channel
        if isinstance(selector, (int, str)):
            self.open(selector)
        else:
            self._channel = selector

    def __enter__(self) -> "SMBus":
        if self._closed:
            raise ValueError("bus is closed")
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            if self._channel is not None:
                self._channel.close()

    def open(self, bus: int | str) -> None:
        """Open a logical route; route configuration is not implemented."""
        raise UnsupportedOperationError("I2C logical route selection is not implemented")

    def _require_channel(self) -> I2cChannel:
        if self._closed:
            raise ValueError("bus is closed")
        if self._channel is None:
            raise UnsupportedOperationError("I2C logical route selection is not implemented")
        return self._channel

    @property
    def pec(self) -> bool:
        """PEC state is not available until PEC is implemented."""
        raise UnsupportedOperationError("SMBus PEC is not supported")

    @pec.setter
    def pec(self, value: bool) -> None:
        raise UnsupportedOperationError("SMBus PEC is not supported")

    @property
    def funcs(self) -> int:
        """Linux I2C functionality flags are not available."""
        raise UnsupportedOperationError("SMBus functionality flags are not implemented")

    def enable_pec(self, enable: bool = True) -> None:
        """PEC configuration is not implemented."""
        raise UnsupportedOperationError("SMBus PEC is not supported")

    def _transfer(self, address: int, write: bytes, read_length: int, *, probe: bool = False) -> bytes:
        channel = self._require_channel()
        if self._failed:
            raise CompletionUnknownError("channel cannot be reused after a transport failure")
        _address(address)
        limits = channel.capabilities
        if len(write) > limits.max_write or read_length > limits.max_read:
            raise ValueError("transfer exceeds channel limits")
        if not write and not read_length:
            if not probe:
                raise ValueError("empty transfer is not a probe")
            if not limits.probe:
                raise UnsupportedOperationError("address probe is not supported")
        if write and read_length and not limits.write_read:
            raise UnsupportedOperationError("combined write-read is not supported")
        try:
            result = channel.transfer(address, write, read_length)
        except TransportError:
            self._failed = True
            channel.invalidate()
            raise
        except OSError as exc:
            self._failed = True
            channel.invalidate()
            raise CompletionUnknownError("channel I/O failed; completion is unknown") from exc
        if not isinstance(result, bytes) or len(result) != read_length:
            self._failed = True
            channel.invalidate()
            raise CompletionUnknownError("invalid transfer response; channel cannot be reused")
        return result

    def write_quick(self, i2c_addr: int, force: bool | None = None) -> None:
        _force(force)
        self._transfer(i2c_addr, b"", 0, probe=True)

    def read_quick(self, i2c_addr: int, force: bool | None = None) -> None:
        """Address-read probes have no OHBP v1 equivalent."""
        raise UnsupportedOperationError("SMBus read quick is not supported")

    def process_call(self, i2c_addr: int, register: int, value: int, force: bool | None = None) -> int:
        """SMBus process calls are not implemented."""
        raise UnsupportedOperationError("SMBus process call is not supported")

    def read_block_data(self, i2c_addr: int, register: int, force: bool | None = None) -> list[int]:
        """Variable-length SMBus block reads are not implemented."""
        raise UnsupportedOperationError("SMBus block read is not supported")

    def write_block_data(self, i2c_addr: int, register: int, data: Sequence[int], force: bool | None = None) -> None:
        """SMBus block writes are not implemented."""
        raise UnsupportedOperationError("SMBus block write is not supported")

    def block_process_call(self, i2c_addr: int, register: int, data: Sequence[int], force: bool | None = None) -> list[int]:
        """SMBus block process calls are not implemented."""
        raise UnsupportedOperationError("SMBus block process call is not supported")

    def read_byte(self, i2c_addr: int, force: bool | None = None) -> int:
        _force(force)
        return self._transfer(i2c_addr, b"", 1)[0]

    def write_byte(self, i2c_addr: int, value: int, force: bool | None = None) -> None:
        _force(force)
        self._transfer(i2c_addr, bytes([_byte(value)]), 0)

    def read_byte_data(self, i2c_addr: int, register: int, force: bool | None = None) -> int:
        _force(force)
        return self._transfer(i2c_addr, bytes([_byte(register)]), 1)[0]

    def write_byte_data(self, i2c_addr: int, register: int, value: int, force: bool | None = None) -> None:
        _force(force)
        self._transfer(i2c_addr, bytes([_byte(register), _byte(value)]), 0)

    def read_word_data(self, i2c_addr: int, register: int, force: bool | None = None) -> int:
        _force(force)
        return int.from_bytes(self._transfer(i2c_addr, bytes([_byte(register)]), 2), "little")

    def write_word_data(self, i2c_addr: int, register: int, value: int, force: bool | None = None) -> None:
        _force(force)
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 0xFFFF:
            raise ValueError("value must be a 16-bit word")
        self._transfer(i2c_addr, bytes([_byte(register)]) + value.to_bytes(2, "little"), 0)

    def read_i2c_block_data(self, i2c_addr: int, register: int, length: int, force: bool | None = None) -> list[int]:
        _force(force)
        return list(self._transfer(i2c_addr, bytes([_byte(register)]), _length(length, 32)))

    def write_i2c_block_data(self, i2c_addr: int, register: int, data: Sequence[int], force: bool | None = None) -> None:
        _force(force)
        _length(len(data), 32)
        self._transfer(i2c_addr, bytes([_byte(register), *(_byte(v) for v in data)]), 0)

    def read(self, address: int, length: int) -> bytes:
        """Perform one raw read, without probing or splitting the transfer."""
        return self._transfer(address, b"", _length(length, self._require_channel().capabilities.max_read))

    def write(self, address: int, data: bytes) -> None:
        """Perform one raw write."""
        if not isinstance(data, bytes) or not data:
            raise ValueError("write data must be nonempty bytes")
        self._transfer(address, data, 0)

    def write_read(self, address: int, data: bytes, length: int) -> bytes:
        """Perform one atomic write followed by repeated START and read."""
        if not isinstance(data, bytes) or not data:
            raise ValueError("write data must be nonempty bytes")
        return self._transfer(address, data, _length(length, self._require_channel().capabilities.max_read))

    def i2c_rdwr(self, *messages: I2cMessage) -> None:
        """Submit one read, one write, or one combined write/read transaction."""
        if not all(isinstance(message, I2cMessage) for message in messages):
            raise TypeError("i2c_rdwr requires I2cMessage objects")
        if len(messages) == 1:
            message = messages[0]
            if message._reading:
                message._data = self._transfer(message._address, b"", len(message._data))
            else:
                self._transfer(message._address, message._data, 0)
        elif (
            len(messages) == 2
            and not messages[0]._reading
            and messages[1]._reading
            and messages[0]._address == messages[1]._address
        ):
            write, read = messages
            read._data = self._transfer(write._address, write._data, len(read._data))
        else:
            raise UnsupportedOperationError("message sequence cannot be represented as one transaction")
