# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""I²C message phases for SMBus-style operations."""

from collections.abc import Iterator, Sequence

from openhidbus.i2c.validation import _address, _byte, _length


class I2cMessage:
    """A read or write phase for :meth:`SMBus.i2c_rdwr`.

    Direct construction requires nonempty bytes of at most 1012 bytes and a
    boolean direction. Channel-specific limits are checked before submission.
    """

    def __init__(self, address: int, data: bytes, *, reading: bool):
        self._address = _address(address)
        if not isinstance(data, bytes):
            raise ValueError("message data must be bytes")
        if not isinstance(reading, bool):
            raise ValueError("reading must be a boolean")
        _length(len(data), 1012)
        self._data = data
        self._reading = reading

    @classmethod
    def read(cls, address: int, length: int) -> "I2cMessage":
        """Create a read phase of the requested length."""
        return cls(address, bytes(_length(length, 1012)), reading=True)

    @classmethod
    def write(
        cls, address: int, data: Sequence[int] | None = None, *,
        buf: Sequence[int] | None = None,
    ) -> "I2cMessage":
        """Create a write phase from a nonempty sequence of bytes."""
        if data is None:
            if buf is None:
                raise TypeError("provide exactly one of data or buf")
            data = buf
        elif buf is not None:
            raise TypeError("provide exactly one of data or buf")
        _length(len(data), 1012)
        return cls(address, bytes(_byte(value) for value in data), reading=False)

    def __iter__(self) -> Iterator[int]:
        return iter(self._data)

    def __bytes__(self) -> bytes:
        return self._data
