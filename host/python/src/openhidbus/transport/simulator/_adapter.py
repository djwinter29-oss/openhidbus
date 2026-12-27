"""Explicit simulator adapter; this is not a physical HID backend."""

from threading import RLock
from typing import cast

from ...errors import (
    DeviceError,
    SessionMismatchError,
    TransportError,
    UnsupportedOperationError,
    _cleanup_preserving_error,
)
from ...i2c.capabilities import I2cCapabilities
from ...i2c.channel import I2cChannel
from ...i2c.clock import I2cClock
from ...i2c.info import I2cInfo
from ...i2c.transfer import I2cTransfer, I2cTransferResult
from ...protocol.identity import DeviceIdentity
from ...protocol.reset import _validate_reset_ready
from ...spi.capabilities import SpiCapabilities
from ...spi.channel import SpiChannel, SpiExchangeResult
from ...spi.clock import SpiClock
from ...spi.config import verify_spidev_settings
from ...spi.info import SpiInfo
from ...spi.transfer import SpiExchange, SpiTransferResult
from ._connection import Connection
from ._session import Session


class SimulatorAdapter:
    """A private simulated adapter session obtained from :func:`open_simulator`."""

    def __init__(
        self, session: Session, identity: DeviceIdentity, i2c: I2cInfo, spi: SpiInfo
    ) -> None:
        self._session = session
        self.identity = identity
        self._i2c = i2c
        self._spi = spi
        self._lock = RLock()
        self._claimed: set[int] = set()
        self._closed = False
        self._i2c_clock: int | None = None
        self._spi_clock: int | None = None

    def __enter__(self) -> "SimulatorAdapter":
        if self._closed:
            raise ValueError("adapter is closed")
        return self

    def __exit__(self, exc_type: object, exc: BaseException | None, traceback: object) -> None:
        _cleanup_preserving_error(self.close, exc)

    def _claim(self, report_id: int) -> None:
        with self._lock:
            if self._closed:
                raise ValueError("adapter is closed")
            if report_id in self._claimed:
                raise ValueError("simulator channel is already in use")
            self._claimed.add(report_id)

    def _release(self, report_id: int) -> None:
        with self._lock:
            self._claimed.discard(report_id)

    def i2c_info(self, channel: int) -> I2cInfo:
        """Read and validate the current simulated I²C INFO."""
        if type(channel) is not int or channel != 0:
            raise ValueError("I2C channel is not advertised")
        try:
            return self._read_i2c_info()
        except SessionMismatchError as exc:
            exc.affected_report_ids = self._session.invalidate_all()
            raise
        except ValueError as exc:
            self._session.invalidate(0x21)
            raise TransportError("invalid simulator I2C INFO") from exc

    def spi_info(self, channel: int) -> SpiInfo:
        """Read and validate the current simulated SPI INFO."""
        if type(channel) is not int or channel != 0:
            raise ValueError("SPI channel is not advertised")
        try:
            return self._read_spi_info()
        except SessionMismatchError as exc:
            exc.affected_report_ids = self._session.invalidate_all()
            raise
        except ValueError as exc:
            self._session.invalidate(0x41)
            raise TransportError("invalid simulator SPI INFO") from exc

    def _read_i2c_info(self) -> I2cInfo:
        return I2cInfo.from_report(self.identity, 0, self._session.feature(0x20))

    def _read_spi_info(self) -> SpiInfo:
        return SpiInfo.from_report(self.identity, 0, self._session.feature(0x40))

    def i2c_channel(self, channel: int) -> I2cChannel:
        """Claim and prepare the simulated I²C channel."""
        if type(channel) is not int or channel != 0:
            raise ValueError("I2C channel is not advertised")
        self._claim(0x21)
        try:
            return _I2cChannel(self)
        except BaseException:
            self._release(0x21)
            raise

    def spi_channel(self, channel: int) -> SpiChannel:
        """Claim the simulated SPI channel."""
        if type(channel) is not int or channel != 0:
            raise ValueError("SPI channel is not advertised")
        self._claim(0x41)
        try:
            return _SpiChannel(self)
        except BaseException:
            self._release(0x41)
            raise

    def close(self) -> None:
        """Close the simulated session and invalidate its channels."""
        with self._lock:
            if not self._closed:
                self._closed = True
                self._session.close()


class _Channel:
    def __init__(self, adapter: SimulatorAdapter, report_id: int) -> None:
        self._adapter = adapter
        self._session = adapter._session
        self._report_id = report_id
        self._lock = RLock()
        self._closed = False

    def _check(self) -> None:
        if self._closed:
            raise ValueError("channel is closed")

    def _status(self, status: int, write_count: int = 0, data: bytes = b"") -> None:
        if status:
            if status == 0x0B:
                self._session.invalidate_all()
            elif status == 0x0A or status >= 0x10:
                self._session.invalidate(self._report_id)
            raise DeviceError(status, write_count, data)

    def invalidate(self) -> None:
        self._session.invalidate(self._report_id)

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._closed = True
                self._adapter._release(self._report_id)


class _I2cChannel(_Channel):
    def __init__(self, adapter: SimulatorAdapter) -> None:
        super().__init__(adapter, 0x21)
        self.capabilities: I2cCapabilities = adapter._i2c.capabilities
        info = adapter.i2c_info(0)
        if info.capabilities != self.capabilities or info.state not in (0, 3):
            self.invalidate()
            raise TransportError("simulator I2C channel is not ready")
        if (info.state == 3) != (adapter._i2c_clock is None):
            error = SessionMismatchError("simulator I2C clock state changed unexpectedly")
            error.affected_report_ids = self._session.invalidate_all()
            raise error
        if info.state == 0 and info.clock_hz != adapter._i2c_clock:
            self.invalidate()
            raise TransportError("simulator I2C clock changed unexpectedly")
        if info.state == 3:
            result = self._session.execute(0x21, lambda seq: I2cClock(seq, info.clock_hz))
            status, clock = cast(tuple[int, int | None], result)
            self._status(status)

            def verify() -> None:
                current = adapter._read_i2c_info()
                if current.state != 0 or current.clock_hz != clock or current.capabilities != self.capabilities:
                    raise TransportError("simulator I2C clock INFO mismatch")

            self._session.confirm(0x21, verify)
            adapter._i2c_clock = clock

    def transfer(self, address: int, write: bytes, read_length: int) -> bytes:
        with self._lock:
            self._check()
            result = self._session.execute(
                0x21, lambda seq: I2cTransfer(seq, address, write, read_length, self.capabilities)
            )
            transfer = cast(I2cTransferResult, result)
            self._status(transfer.status, transfer.write_count, transfer.read_data)
            return transfer.read_data

    def transfer_counted(
        self, address: int, write: bytes, max_read_count: int
    ) -> I2cTransferResult:
        raise UnsupportedOperationError("simulator does not support count-prefixed reads")

    def probe_read(self, address: int) -> I2cTransferResult:
        raise UnsupportedOperationError("simulator does not support read-direction probes")


class _SpiChannel(_Channel):
    def __init__(self, adapter: SimulatorAdapter) -> None:
        super().__init__(adapter, 0x41)
        self.capabilities: SpiCapabilities = adapter._spi.capabilities

    def exchange(
        self, chip_select: int, mode: int, lsb_first: bool, cs_high: bool,
        speed_hz: int, write: bytes, read_length: int,
    ) -> SpiExchangeResult:
        with self._lock:
            self._check()
            SpiExchange(1, chip_select, mode, lsb_first, cs_high, False,
                        write, read_length, self.capabilities)
            before = self._adapter.spi_info(0)
            if before.capabilities != self.capabilities or before.state not in (0, 3):
                self.invalidate()
                raise TransportError("simulator SPI channel is not ready")
            if (before.state == 3) != (self._adapter._spi_clock is None):
                error = SessionMismatchError("simulator SPI clock state changed unexpectedly")
                error.affected_report_ids = self._session.invalidate_all()
                raise error
            if before.state == 0 and before.clock_hz != self._adapter._spi_clock:
                self.invalidate()
                raise TransportError("simulator SPI clock changed unexpectedly")
            verify_spidev_settings(before, 0)
            result = self._session.execute(
                0x41, lambda seq: SpiClock(
                    seq, speed_hz, before.capabilities.min_hz,
                    before.capabilities.max_hz, before.clock_hz,
                )
            )
            status, clock = cast(tuple[int, int | None], result)
            self._status(status)

            def verify() -> None:
                after = self._adapter._read_spi_info()
                if after.state != 0 or after.clock_hz != clock or after.capabilities != before.capabilities:
                    raise TransportError("simulator SPI clock INFO mismatch")
                verify_spidev_settings(after, 0)

            self._session.confirm(0x41, verify)
            self._adapter._spi_clock = clock
            result = self._session.execute(
                0x41, lambda seq: SpiExchange(
                    seq, chip_select, mode, lsb_first, cs_high, False,
                    write, read_length, self.capabilities,
                )
            )
            transfer = cast(SpiTransferResult, result)
            self._status(transfer.status, transfer.write_count, transfer.read_data)
            if clock is None:
                raise TransportError("simulator clock response is missing")
            return SpiExchangeResult(transfer.read_data, clock)


def open_simulator(port: int) -> SimulatorAdapter:
    """Connect to a local simulator; every connection starts a private session."""
    connection = Connection(port)
    try:
        identity = DeviceIdentity.from_report(connection.feature(1))
        if identity.i2c_count != 1 or identity.spi_count != 1:
            raise TransportError("unexpected simulator channel counts")
        i2c_id = identity.i2c_report_ids()[0]
        spi_id = identity.spi_report_ids()[0]
        i2c = I2cInfo.from_report(identity, 0, connection.feature(i2c_id[0]))
        spi = SpiInfo.from_report(identity, 0, connection.feature(spi_id[0]))
        _validate_reset_ready(connection.feature(0x02))
        if i2c.state != 3 or spi.state != 3:
            raise TransportError("simulator did not start a fresh session")
        session = Session(connection, {
            i2c_id[1]: (i2c.capabilities.max_message_size, 0),
            spi_id[1]: (spi.capabilities.max_message_size, 0),
        })
        return SimulatorAdapter(session, identity, i2c, spi)
    except ValueError as exc:
        error = TransportError("invalid simulator identity or INFO")
        _cleanup_preserving_error(connection.close, error)
        raise error from exc
    except BaseException as exc:
        _cleanup_preserving_error(connection.close, exc)
        raise
