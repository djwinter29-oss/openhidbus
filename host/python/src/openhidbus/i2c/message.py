# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""I²C message phases for SMBus-style operations."""

from collections.abc import Iterator, Sequence
from itertools import repeat

from openhidbus.i2c.validation import _byte, _length
from openhidbus.ohbp import I2cAddress


class I2cMessage:
    """A read or write phase for :meth:`SMBus.i2c_rdwr`.

    Direct construction requires nonempty bytes and a boolean direction. The
    channel's advertised limits are checked before submission.
    """

    def __init__(self, address: int, data: bytes, *, reading: bool):
        self._address = I2cAddress.seven_bit(address).value
        if not isinstance(data, bytes):
            raise ValueError("message data must be bytes")
        if not isinstance(reading, bool):
            raise ValueError("reading must be a boolean")
        self._length = _length(len(data))
        self._data: bytes | None = data
        self._reading = reading

    @classmethod
    def read(cls, address: int, length: int) -> "I2cMessage":
        """Create a read phase of the requested length.

        The receive buffer is allocated only when data arrives, so a length
        above the channel limit is rejected without allocating it.
        """
        message = cls.__new__(cls)
        message._address = I2cAddress.seven_bit(address).value
        message._length = _length(length)
        message._data = None
        message._reading = True
        return message

    @classmethod
    def write(
        cls,
        address: int,
        data: Sequence[int] | None = None,
        *,
        buf: Sequence[int] | None = None,
    ) -> "I2cMessage":
        """Create a write phase from a nonempty sequence of bytes."""
        if data is None:
            if buf is None:
                raise TypeError("provide exactly one of data or buf")
            data = buf
        elif buf is not None:
            raise TypeError("provide exactly one of data or buf")
        _length(len(data))
        return cls(address, bytes(_byte(value) for value in data), reading=False)

    @property
    def addr(self) -> int:
        """Seven-bit target address."""
        return self._address

    @property
    def flags(self) -> int:
        """Linux ``I2C_M_RD`` (``0x0001``) for a read phase, otherwise 0."""
        return 0x0001 if self._reading else 0

    @property
    def len(self) -> int:
        """Phase length in bytes."""
        return self._length

    def __len__(self) -> int:
        return self._length

    def __iter__(self) -> Iterator[int]:
        return iter(self._data) if self._data is not None else repeat(0, self._length)

    def __bytes__(self) -> bytes:
        return self._data if self._data is not None else bytes(self._length)
