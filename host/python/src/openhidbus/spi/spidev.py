# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""spidev-style API operations over a prepared SPI channel."""

import sys
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from openhidbus.errors import (
    CompletionUnknownError,
    NotFoundError,
    UnsupportedOperationError,
    _check_limit,
    _cleanup_preserving_error,
    _run_channel_operation,
)
from openhidbus.ohbp import SpiCapabilities, SpiChannel, SpiExchangeResult, SpiInfo
from openhidbus.spi.validation import _data, _speed

if TYPE_CHECKING:
    from openhidbus.ohbp import Adapter


def verify_spidev_settings(info: SpiInfo, expected_polarity_mask: int) -> None:
    """Check a validated INFO snapshot against board wiring and SpiDev settings.

    The caller must supply the trusted board-wide polarity mask and ensure
    the snapshot still represents the committed configuration.
    """
    if not isinstance(info, SpiInfo):
        raise ValueError("validated SPI INFO is required")
    if (
        not isinstance(expected_polarity_mask, int)
        or isinstance(expected_polarity_mask, bool)
        or not 0 <= expected_polarity_mask < 1 << info.capabilities.cs_count
    ):
        raise ValueError("invalid expected SPI polarity mask")
    if info.capabilities.cs_high != expected_polarity_mask:
        raise UnsupportedOperationError("SPI polarity does not match board wiring")
    if info.settings or info.post_transfer_delay_us or info.word_delay_us not in (0, 0xFF):
        raise UnsupportedOperationError(
            "SPI configuration does not match SpiDev's four-wire, automatic-select, "
            "zero-delay settings"
        )


def _unsupported_flag(name: str, value: bool) -> None:
    if not isinstance(value, bool):
        raise TypeError(f"The {name} attribute must be boolean")
    if value:
        raise UnsupportedOperationError(f"SPI {name} is not supported")


class SpiDev:
    """spidev-style SPI device on a channel of an OpenHIDBus adapter.

    ``SpiDev(bus, client)`` or :meth:`open` opens SPI channel ``bus`` of the
    first adapter on the system and uses chip select ``client``; pass
    ``adapter=`` (a selector or an open
    :class:`~openhidbus.ohbp.Adapter`) to select a particular adapter. Like
    Linux spidev, the channel is assumed to have no external selects, and the
    adapter's current chip-select polarity is used unless
    ``cs_polarity_mask=`` gives the board wiring. An explicitly supplied
    channel can also be wrapped and is owned by this instance. Factory adapters
    are borrowed, not closed by the wrapper. Without a speed, an exchange uses
    the reported clock.
    """

    __slots__ = (
        "_channel",
        "_chip_select",
        "_closed",
        "_speed_hz",
        "_committed_speed_hz",
        "_mode",
        "_lsbfirst",
        "_cshigh",
        "_polarity_mask",
        "_handle",
        "_bus",
        "_adapter_choice",
        "_polarity_choice",
    )

    def __init__(
        self,
        bus: SpiChannel | int | None = None,
        client: int | None = None,
        *,
        adapter: "Adapter | str | None" = None,
        cs_polarity_mask: int | None = None,
    ):
        channel, chip_select = bus, client
        self._channel: SpiChannel | None = None
        self._handle: Adapter | None = None
        self._bus = 0
        self._adapter_choice = adapter
        self._polarity_choice = cs_polarity_mask
        self._chip_select = 0
        self._polarity_mask = 0
        self._closed = False
        self._speed_hz = 0
        self._committed_speed_hz: int | None = None
        self._mode = 0
        self._lsbfirst = False
        self._cshigh = False
        if channel is None:
            if chip_select is not None:
                raise ValueError("chip select requires an SPI channel")
        elif isinstance(channel, int):
            if chip_select is None:
                raise ValueError("SPI client (chip select) is required with a bus")
            self.open(channel, chip_select)
        else:
            self._bind(channel, chip_select)

    def _bind(self, channel: SpiChannel, chip_select: int | None) -> None:
        if not callable(getattr(channel, "exchange", None)):
            raise TypeError(f"unexpected SPI bus type {type(channel).__name__}")
        if not isinstance(chip_select, int) or isinstance(chip_select, bool) or chip_select < 0:
            raise ValueError("chip select must be a nonnegative integer")
        if chip_select >= channel.capabilities.cs_count:
            raise NotFoundError("chip select is not advertised")
        polarity_mask = channel.board_polarity_mask
        if (
            not isinstance(polarity_mask, int)
            or isinstance(polarity_mask, bool)
            or not 0 <= polarity_mask < 1 << channel.capabilities.cs_count
        ):
            raise ValueError("invalid board-wide SPI polarity mask")
        if self._polarity_choice is not None and self._polarity_choice != polarity_mask:
            raise UnsupportedOperationError("SPI polarity mask does not match the channel")
        self._channel = channel
        self._chip_select = chip_select
        self._polarity_mask = polarity_mask
        self._cshigh = bool(polarity_mask & (1 << chip_select))

    def __del__(self, _finalizing: Callable[[], bool] = sys.is_finalizing) -> None:
        # At interpreter shutdown no close worker can start; the HID owner
        # process exits when this process does.
        # A failed constructor call can leave the slots unset.
        if not _finalizing() and hasattr(self, "_closed"):
            self.close()

    def __enter__(self) -> "SpiDev":
        if self._closed:
            raise ValueError("SPI device is closed")
        return self

    def __exit__(self, exc_type: object, exc: BaseException | None, traceback: object) -> None:
        _cleanup_preserving_error(self.close, exc)

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            channel = self._channel
            self._channel = None
            try:
                if channel is not None and self._handle is None:
                    channel.close()
            finally:
                self._handle = None

    def open(self, bus: int, device: int) -> None:
        """Open SPI channel ``bus`` of the selected adapter with chip select ``device``."""
        from openhidbus.ohbp import Adapter, get_adapter

        for value, name in ((bus, "bus"), (device, "device")):
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError(f"SPI {name} must be a nonnegative integer")
        if self._channel is not None or self._handle is not None:
            raise ValueError("SPI device is already open")
        choice = self._adapter_choice
        adapter = choice if isinstance(choice, Adapter) else get_adapter(choice)
        if adapter is None:
            raise NotFoundError("no matching OHBP HID interface was found")
        mask = self._polarity_choice
        info = adapter.get_spi_info(bus)
        if mask is None:
            mask = info.capabilities.cs_high
        adapter.spi_setup(bus, mask, no_external_selects=True)
        if device >= adapter.get_spi_info(bus).capabilities.cs_count:
            raise NotFoundError("chip select is not advertised")
        self._chip_select = device
        self._polarity_mask = mask
        self._cshigh = bool(mask & (1 << device))
        self._handle = adapter
        self._bus = bus
        self._closed = False
        self._speed_hz = 0
        self._committed_speed_hz = None
        self._mode = 0
        self._lsbfirst = False

    def open_path(self, path: str) -> None:
        """Open ``/dev/spidevB.C`` as SPI channel B with chip select C."""
        prefix = "/dev/spidev"
        text = path[len(prefix) :] if isinstance(path, str) and path.startswith(prefix) else ""
        bus, dot, device = text.partition(".")
        if not dot or not bus.isdecimal() or not device.isdecimal():
            raise ValueError("SPI path must be /dev/spidevB.C")
        self.open(int(bus), int(device))

    def _require_channel(self) -> SpiChannel:
        if self._closed:
            raise ValueError("SPI device is closed")
        if self._channel is None:
            raise ValueError("SPI device is not open")
        return self._channel

    def _capabilities(self) -> SpiCapabilities:
        if self._closed:
            raise ValueError("SPI device is closed")
        if self._handle is not None:
            return self._handle.get_spi_info(self._bus).capabilities
        return self._require_channel().capabilities

    def _invalidate(self) -> None:
        if self._handle is not None:
            self._handle.spi_invalidate(self._bus)
        else:
            self._require_channel().invalidate()

    @property
    def no_cs(self) -> bool:
        """Return False: Disabling chip select is not supported."""
        return False

    @no_cs.setter
    def no_cs(self, value: bool) -> None:
        _unsupported_flag("no_cs", value)

    @property
    def threewire(self) -> bool:
        """Return False: Three-wire SPI is not supported."""
        return False

    @threewire.setter
    def threewire(self, value: bool) -> None:
        _unsupported_flag("threewire", value)

    @property
    def loop(self) -> bool:
        """Return False: SPI loopback mode is not supported."""
        return False

    @loop.setter
    def loop(self, value: bool) -> None:
        _unsupported_flag("loop", value)

    @property
    def read0(self) -> bool:
        """Return False: SPI read0 is not supported."""
        return False

    @read0.setter
    def read0(self, value: bool) -> None:
        _unsupported_flag("read0", value)

    @property
    def mosi_idle_low(self) -> bool:
        """Return False: SPI MOSI idle-level control is not supported."""
        return False

    @mosi_idle_low.setter
    def mosi_idle_low(self, value: bool) -> None:
        _unsupported_flag("mosi_idle_low", value)

    @property
    def mode(self) -> int:
        return self._mode

    @mode.setter
    def mode(self, value: int) -> None:
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 3:
            raise ValueError("SPI mode must be between 0 and 3")
        if not self._capabilities().modes & (1 << value):
            raise UnsupportedOperationError("SPI mode is not supported")
        self._mode = value

    @property
    def lsbfirst(self) -> bool:
        return self._lsbfirst

    @lsbfirst.setter
    def lsbfirst(self, value: bool) -> None:
        if not isinstance(value, bool):
            raise ValueError("lsbfirst must be a boolean")
        if value and not self._capabilities().lsb_first:
            raise UnsupportedOperationError("LSB-first is not supported")
        self._lsbfirst = value

    @property
    def cshigh(self) -> bool:
        return self._cshigh

    @cshigh.setter
    def cshigh(self, value: bool) -> None:
        if not isinstance(value, bool):
            raise ValueError("cshigh must be a boolean")
        self._capabilities()
        if value != bool(self._polarity_mask & (1 << self._chip_select)):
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
        """Return the requested ceiling, never the last observed clock."""
        return self._speed_hz

    @max_speed_hz.setter
    def max_speed_hz(self, value: int) -> None:
        minimum_hz = self._capabilities().min_hz
        self._speed_hz = _speed(value, minimum_hz)
        self._committed_speed_hz = None

    @property
    def committed_speed_hz(self) -> int | None:
        """Clock used by the last successful exchange, or None before one."""
        return self._committed_speed_hz

    def _check_request(self, caps: SpiCapabilities, write: bytes, read_length: int) -> None:
        if not caps.modes & (1 << self._mode):
            raise UnsupportedOperationError("SPI mode is not supported")
        if self._cshigh != bool(self._polarity_mask & (1 << self._chip_select)):
            raise UnsupportedOperationError("chip-select polarity does not match the channel")
        if self._lsbfirst and not caps.lsb_first:
            raise UnsupportedOperationError("LSB-first is not supported")
        if not write and not read_length:
            raise ValueError("empty SPI exchange")
        _check_limit("SPI write", len(write), "max_write", caps.max_write)
        _check_limit("SPI read", read_length, "max_read", caps.max_read)
        _check_limit(
            "SPI exchange", max(len(write), read_length), "max_exchange", caps.max_exchange
        )

    def _exchange(self, write: bytes, read_length: int, speed_hz: int = 0) -> bytes:
        caps = self._capabilities()
        self._check_request(caps, write, read_length)
        requested_speed = speed_hz or self._speed_hz
        speed = _speed(requested_speed, caps.min_hz) if requested_speed else None
        try:
            result = _run_channel_operation(
                lambda: (
                    self._handle.spi_transfer(
                        self._bus,
                        self._chip_select,
                        write,
                        read_length,
                        mode=self._mode,
                        lsb_first=self._lsbfirst,
                        speed_hz=speed,
                    )
                    if self._handle is not None
                    else self._require_channel().exchange(
                        self._chip_select,
                        self._mode,
                        self._lsbfirst,
                        self._cshigh,
                        speed,
                        write,
                        read_length,
                    )
                ),
                (
                    self._invalidate
                    if self._handle is not None
                    else self._require_channel().invalidate
                ),
            )
        except UnsupportedOperationError:
            raise
        except BaseException:
            self._committed_speed_hz = None
            raise
        if not _valid_exchange_result(result, caps, speed, read_length):
            self._committed_speed_hz = None
            error = CompletionUnknownError("invalid SPI response; completion is unknown")
            _cleanup_preserving_error(self._invalidate, error, action="Channel invalidation")
            raise error
        self._committed_speed_hz = result.clock_hz
        return result.data

    def xfer(
        self, values: Sequence[int], speed_hz: int = 0, delay_usec: int = 0, bits_per_word: int = 0
    ) -> list[int] | tuple[int, ...]:
        """Exchange bytes in one chip-select interval.

        As in ``spidev``, a list argument receives the read bytes and is
        returned, a tuple argument returns a new tuple, and any other sequence
        returns a new list.
        """
        received = self._xfer(values, speed_hz, delay_usec, bits_per_word)
        if isinstance(values, list):
            values[:] = received
            return values
        if isinstance(values, tuple):
            return tuple(received)
        return list(received)

    def xfer2(
        self, values: Sequence[int], speed_hz: int = 0, delay_usec: int = 0, bits_per_word: int = 0
    ) -> list[int] | tuple[int, ...]:
        """Exchange bytes in one chip-select interval, returning them like ``xfer``."""
        return self.xfer(values, speed_hz, delay_usec, bits_per_word)

    def xfer3(
        self, values: Sequence[int], speed_hz: int = 0, delay_usec: int = 0, bits_per_word: int = 0
    ) -> tuple[int, ...]:
        """Exchange bytes without splitting an oversized request; returns a tuple."""
        return tuple(self._xfer(values, speed_hz, delay_usec, bits_per_word))

    def _xfer(
        self, values: Sequence[int], speed_hz: int, delay_usec: int, bits_per_word: int
    ) -> bytes:
        if not isinstance(speed_hz, int) or isinstance(speed_hz, bool) or speed_hz < 0:
            raise ValueError("invalid SPI speed")
        if delay_usec != 0:
            raise UnsupportedOperationError("SPI transfer delay is not supported")
        if bits_per_word not in (0, 8) or isinstance(bits_per_word, bool):
            raise UnsupportedOperationError("only 8-bit SPI words are supported")
        data = _data(values, self._capabilities().max_write)
        return self._exchange(data, len(data), speed_hz)

    def fileno(self) -> int:
        """Raise: the adapter has no OS file descriptor for ioctl or polling."""
        raise UnsupportedOperationError("SPI fileno is not available for an OHBP adapter")

    def readbytes(self, n: int) -> list[int]:
        """Read ``n`` bytes using zero as the transmitted fill byte.

        Unlike upstream spidev, which reads one byte for ``n < 1``, a
        nonpositive length raises :class:`ValueError`.
        """
        if not isinstance(n, int) or isinstance(n, bool) or n <= 0:
            raise ValueError("SPI read length must be positive")
        return list(self._exchange(b"", n))

    def writebytes(self, values: Sequence[int]) -> None:
        """Write bytes in one chip-select interval."""
        self._exchange(
            _data(values, self._capabilities().max_write),
            0,
        )

    def writebytes2(self, values: Sequence[int]) -> None:
        """Write bytes without splitting an oversized request."""
        self.writebytes(values)


def _valid_exchange_result(
    result: object, caps: SpiCapabilities, speed: int | None, read_length: int
) -> bool:
    if (
        not isinstance(result, SpiExchangeResult)
        or not isinstance(result.data, bytes)
        or len(result.data) != read_length
        or not isinstance(result.clock_hz, int)
        or isinstance(result.clock_hz, bool)
    ):
        return False
    if not caps.min_hz <= result.clock_hz <= caps.max_hz:
        return False
    return speed is None or result.clock_hz <= min(speed, caps.max_hz)
