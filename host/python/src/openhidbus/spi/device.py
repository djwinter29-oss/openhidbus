"""spidev-style SPI operations over a prepared channel."""

from collections.abc import Sequence

from ..errors import CompletionUnknownError, TransportError, UnsupportedOperationError
from .channel import SpiChannel, SpiExchangeResult


class SpiDev:
    """SPI device on an explicitly supplied channel and chip select.

    This is not a drop-in ``spidev`` replacement. The instance owns the
    supplied channel; ``max_speed_hz`` must be set before an exchange.
    """

    __slots__ = (
        "_channel", "_chip_select", "_closed", "_failed", "_speed_hz",
        "_committed_speed_hz", "_mode", "_lsbfirst", "_cshigh",
    )

    def __init__(self, channel: SpiChannel, chip_select: int):
        if not isinstance(chip_select, int) or isinstance(chip_select, bool) or not 0 <= chip_select < channel.capabilities.cs_count:
            raise ValueError("chip select is not advertised")
        self._channel = channel
        self._chip_select = chip_select
        self._closed = False
        self._failed = False
        self._speed_hz = 0
        self._committed_speed_hz: int | None = None
        self._mode = 0
        self._lsbfirst = False
        self._cshigh = False

    def __enter__(self) -> "SpiDev":
        if self._closed:
            raise ValueError("SPI device is closed")
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._channel.close()

    @property
    def mode(self) -> int:
        return self._mode

    @mode.setter
    def mode(self, value: int) -> None:
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 3:
            raise ValueError("SPI mode must be between 0 and 3")
        if not self._channel.capabilities.modes & (1 << value):
            raise UnsupportedOperationError("SPI mode is not supported")
        self._mode = value

    @property
    def lsbfirst(self) -> bool:
        return self._lsbfirst

    @lsbfirst.setter
    def lsbfirst(self, value: bool) -> None:
        if not isinstance(value, bool):
            raise ValueError("lsbfirst must be a boolean")
        if value and not self._channel.capabilities.lsb_first:
            raise UnsupportedOperationError("LSB-first is not supported")
        self._lsbfirst = value

    @property
    def cshigh(self) -> bool:
        return self._cshigh

    @cshigh.setter
    def cshigh(self, value: bool) -> None:
        if not isinstance(value, bool):
            raise ValueError("cshigh must be a boolean")
        if value != bool(self._channel.capabilities.cs_high & (1 << self._chip_select)):
            raise UnsupportedOperationError("chip-select polarity does not match the channel")
        self._cshigh = value

    @property
    def bits_per_word(self) -> int:
        return 8

    @bits_per_word.setter
    def bits_per_word(self, value: int) -> None:
        if value != 8 or isinstance(value, bool):
            raise UnsupportedOperationError("only 8-bit SPI words are supported")

    @property
    def max_speed_hz(self) -> int:
        return self._committed_speed_hz if self._committed_speed_hz is not None else self._speed_hz

    @max_speed_hz.setter
    def max_speed_hz(self, value: int) -> None:
        self._speed_hz = self._validate_speed(value)
        self._committed_speed_hz = None

    @property
    def committed_speed_hz(self) -> int | None:
        """Clock used by the last successful exchange, or None before one."""
        return self._committed_speed_hz

    def _validate_speed(self, value: int) -> int:
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ValueError("SPI speed ceiling must be positive")
        speed = min(value, 0xFFFFFFFF)
        if speed < self._channel.capabilities.min_hz:
            raise ValueError("SPI speed ceiling is below channel minimum")
        return speed

    def _exchange(self, write: bytes, read_length: int, speed_hz: int = 0) -> bytes:
        if self._closed:
            raise ValueError("SPI device is closed")
        if self._failed:
            raise CompletionUnknownError("channel cannot be reused after a transport failure")
        caps = self._channel.capabilities
        if not caps.modes & (1 << self._mode):
            raise UnsupportedOperationError("SPI mode is not supported")
        if self._cshigh != bool(caps.cs_high & (1 << self._chip_select)):
            raise UnsupportedOperationError("chip-select polarity does not match the channel")
        if self._lsbfirst and not caps.lsb_first:
            raise UnsupportedOperationError("LSB-first is not supported")
        if not write and not read_length:
            raise ValueError("empty SPI exchange")
        if len(write) > caps.max_write or read_length > caps.max_read or max(len(write), read_length) > caps.max_exchange:
            raise ValueError("SPI exchange exceeds channel limits")
        speed = self._validate_speed(speed_hz if speed_hz else self._speed_hz)
        try:
            result = self._channel.exchange(
                self._chip_select, self._mode, self._lsbfirst, self._cshigh,
                speed, write, read_length,
            )
        except TransportError:
            self._failed = True
            self._channel.invalidate()
            raise
        except OSError as exc:
            self._failed = True
            self._channel.invalidate()
            raise CompletionUnknownError("channel I/O failed; completion is unknown") from exc
        if (
            not isinstance(result, SpiExchangeResult)
            or not isinstance(result.data, bytes)
            or len(result.data) != read_length
            or not isinstance(result.clock_hz, int)
            or isinstance(result.clock_hz, bool)
            or not caps.min_hz <= result.clock_hz <= min(speed, caps.max_hz)
            or (speed >= caps.max_hz and result.clock_hz != caps.max_hz)
        ):
            self._failed = True
            self._channel.invalidate()
            raise CompletionUnknownError("invalid SPI response; channel cannot be reused")
        self._committed_speed_hz = result.clock_hz
        return result.data

    def _data(self, values: Sequence[int]) -> bytes:
        if not values:
            raise ValueError("SPI data must not be empty")
        if len(values) > self._channel.capabilities.max_write:
            raise ValueError("SPI exchange exceeds channel limits")
        if any(not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= 255 for v in values):
            raise ValueError("SPI values must be bytes")
        return bytes(values)

    def xfer(self, values: Sequence[int], speed_hz: int = 0, delay_usec: int = 0, bits_per_word: int = 0) -> list[int]:
        """Exchange bytes in one chip-select interval."""
        if not isinstance(speed_hz, int) or isinstance(speed_hz, bool) or speed_hz < 0:
            raise ValueError("invalid SPI speed")
        if delay_usec != 0:
            raise UnsupportedOperationError("SPI transfer delay is not supported")
        if bits_per_word not in (0, 8) or isinstance(bits_per_word, bool):
            raise UnsupportedOperationError("only 8-bit SPI words are supported")
        data = self._data(values)
        return list(self._exchange(data, len(data), speed_hz))

    def xfer2(self, values: Sequence[int], speed_hz: int = 0, delay_usec: int = 0, bits_per_word: int = 0) -> list[int]:
        """Exchange bytes in one chip-select interval."""
        return self.xfer(values, speed_hz, delay_usec, bits_per_word)

    def xfer3(self, values: Sequence[int], speed_hz: int = 0, delay_usec: int = 0, bits_per_word: int = 0) -> list[int]:
        """Exchange bytes without splitting an oversized request."""
        return self.xfer(values, speed_hz, delay_usec, bits_per_word)

    def readbytes(self, n: int) -> list[int]:
        """Read bytes using zero as the transmitted fill byte."""
        if not isinstance(n, int) or isinstance(n, bool) or n <= 0:
            raise ValueError("SPI read length must be positive")
        return list(self._exchange(b"", n))

    def writebytes(self, values: Sequence[int]) -> None:
        """Write bytes in one chip-select interval."""
        self._exchange(self._data(values), 0)

    def writebytes2(self, values: Sequence[int]) -> None:
        """Write bytes without splitting an oversized request."""
        self.writebytes(values)
