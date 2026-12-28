"""Full device adapter composed from transport, I²C, and SPI."""

from dataclasses import dataclass

from openhidbus.errors import _cleanup_preserving_error
from openhidbus.i2c import I2cInfo, read_i2c_info
from openhidbus.spi import SpiInfo, read_spi_info
from openhidbus.transport.backend import InvalidFeatureReportError
from openhidbus.transport.channels import HidChannel
from openhidbus.transport.protocol import DeviceIdentity
from openhidbus.transport.session import HidSession, discover_selectors, open_session


@dataclass(frozen=True)
class AdapterStatus:
    """One decoded snapshot of Device Identity and available bus INFO."""

    identity: DeviceIdentity
    i2c_infos: dict[int, I2cInfo]
    spi_infos: dict[int, SpiInfo]
    unavailable_i2c: tuple[int, ...]
    unavailable_spi: tuple[int, ...]


class HidAdapter:
    """Full adapter facade over a raw HID session."""

    def __init__(self, session: HidSession) -> None:
        self._session = session
        self.identity = session.identity
        self._i2c_infos: dict[int, I2cInfo] = {}
        self._spi_infos: dict[int, SpiInfo] = {}
        self._unavailable_i2c: set[int] = set()
        self._unavailable_spi: set[int] = set()
        self.refresh()

    @property
    def selector(self) -> str:
        return self._session.selector

    @property
    def status(self) -> AdapterStatus:
        return AdapterStatus(
            self.identity,
            dict(self._i2c_infos),
            dict(self._spi_infos),
            tuple(sorted(self._unavailable_i2c)),
            tuple(sorted(self._unavailable_spi)),
        )

    def __enter__(self) -> "HidAdapter":
        if self._session.closed:
            raise ValueError("adapter is closed")
        return self

    def __exit__(
        self, exc_type: object, exc: BaseException | None, traceback: object
    ) -> None:
        _cleanup_preserving_error(self.close, exc)

    def i2c_info(self, channel: int) -> I2cInfo:
        if (
            not isinstance(channel, int)
            or isinstance(channel, bool)
            or channel < 0
        ):
            raise ValueError("invalid I2C channel")
        try:
            return self._i2c_infos[channel]
        except KeyError as exc:
            raise ValueError("I2C channel has no valid INFO snapshot") from exc

    def spi_info(self, channel: int) -> SpiInfo:
        if (
            not isinstance(channel, int)
            or isinstance(channel, bool)
            or channel < 0
        ):
            raise ValueError("invalid SPI channel")
        try:
            return self._spi_infos[channel]
        except KeyError as exc:
            raise ValueError("SPI channel has no valid INFO snapshot") from exc

    def refresh(self) -> AdapterStatus:
        """Read every advertised channel INFO into one coherent facade view."""
        i2c_infos: dict[int, I2cInfo] = {}
        spi_infos: dict[int, SpiInfo] = {}
        unavailable_i2c: set[int] = set()
        unavailable_spi: set[int] = set()

        for channel in range(self.identity.i2c_count):
            try:
                i2c_infos[channel] = read_i2c_info(self, channel)
            except (InvalidFeatureReportError, ValueError):
                unavailable_i2c.add(channel)

        for channel in range(self.identity.spi_count):
            try:
                spi_infos[channel] = read_spi_info(self, channel)
            except (InvalidFeatureReportError, ValueError):
                unavailable_spi.add(channel)

        self._i2c_infos = i2c_infos
        self._spi_infos = spi_infos
        self._unavailable_i2c = unavailable_i2c
        self._unavailable_spi = unavailable_spi
        return self.status

    def feature_report(self, report_id: int) -> bytes:
        report = self._session.feature_report(report_id)
        if report_id in (0x20 + 2 * channel for channel in range(self.identity.i2c_count)):
            channel = (report_id - 0x20) // 2
            try:
                self._i2c_infos[channel] = I2cInfo.from_report(
                    self.identity, channel, report
                )
                self._unavailable_i2c.discard(channel)
            except ValueError:
                self._i2c_infos.pop(channel, None)
                self._unavailable_i2c.add(channel)
        if report_id in (0x40 + 2 * channel for channel in range(self.identity.spi_count)):
            channel = (report_id - 0x40) // 2
            try:
                self._spi_infos[channel] = SpiInfo.from_report(
                    self.identity, channel, report
                )
                self._unavailable_spi.discard(channel)
            except ValueError:
                self._spi_infos.pop(channel, None)
                self._unavailable_spi.add(channel)
        return report

    def channel(
        self, report_id: int, max_message_size: int, operation_ms: int
    ) -> HidChannel:
        return self._session.channel(report_id, max_message_size, operation_ms)

    def close(self) -> None:
        self._session.close()


def discover_adapters() -> tuple[str, ...]:
    """List candidate adapter selectors without opening interfaces."""
    return discover_selectors()


def open_adapter(
    selector: str | None = None,
    *,
    reset_usb_on_start: bool = False,
    unverified_bus_io: bool = False,
) -> HidAdapter:
    """Open read-only, reset explicitly, or accept unverified bus I/O.

    Unverified bus I/O can encounter old requests or responses.
    """
    session = open_session(
        selector, reset_usb_on_start=reset_usb_on_start,
        unverified_bus_io=unverified_bus_io,
    )
    try:
        return HidAdapter(session)
    except BaseException as exc:
        _cleanup_preserving_error(session.close, exc)
        raise
