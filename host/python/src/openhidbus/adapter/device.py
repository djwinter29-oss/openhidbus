"""Full device adapter composed from transport, I²C, and SPI."""

from openhidbus.adapter.information import AdapterInformation
from openhidbus.adapter.information import AdapterStatus as AdapterStatus
from openhidbus.errors import _cleanup_preserving_error
from openhidbus.i2c import I2cInfo
from openhidbus.spi import SpiInfo
from openhidbus.transport.channels import HidChannel
from openhidbus.transport.session import HidSession, discover_selectors, open_session


class HidAdapter:
    """Full adapter facade over a raw HID session."""

    def __init__(self, session: HidSession) -> None:
        self._session = session
        self.identity = session.identity
        self._information = AdapterInformation(session)

    @property
    def selector(self) -> str:
        return self._session.selector

    @property
    def status(self) -> AdapterStatus:
        return self._information.status

    def __enter__(self) -> "HidAdapter":
        if self._session.closed:
            raise ValueError("adapter is closed")
        return self

    def __exit__(
        self, exc_type: object, exc: BaseException | None, traceback: object
    ) -> None:
        _cleanup_preserving_error(self.close, exc)

    def i2c_info(self, channel: int) -> I2cInfo:
        return self._information.i2c_info(channel)

    def spi_info(self, channel: int) -> SpiInfo:
        return self._information.spi_info(channel)

    def refresh(self) -> AdapterStatus:
        """Read every advertised channel INFO into a facade view."""
        return self._information.refresh()

    def feature_report(self, report_id: int) -> bytes:
        return self._information.feature_report(report_id)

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
