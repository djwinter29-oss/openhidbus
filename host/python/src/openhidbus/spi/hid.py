"""SPI channel behavior over the generic HID transport."""

from typing import Protocol

from openhidbus.errors import DeviceError, TransportError, UnsupportedOperationError
from openhidbus.spi.channel import SpiChannel, SpiExchangeResult
from openhidbus.spi.clock import SpiClock
from openhidbus.spi.config import SpiConfiguration, verify_spidev_settings
from openhidbus.spi.info import SpiInfo
from openhidbus.spi.transfer import SpiExchange, SpiTransferResult
from openhidbus.transport.channels import HidChannel
from openhidbus.transport.protocol import DeviceIdentity


class SpiHidAdapter(Protocol):
    identity: DeviceIdentity

    def feature_report(self, report_id: int) -> bytes: ...

    def channel(
        self, report_id: int, max_message_size: int, operation_ms: int
    ) -> HidChannel: ...


def read_spi_info(adapter: SpiHidAdapter, channel: int) -> SpiInfo:
    """Decode the current SPI INFO Feature report."""
    if not isinstance(channel, int) or isinstance(channel, bool) or channel < 0:
        raise ValueError("invalid SPI channel")
    if channel >= adapter.identity.spi_count:
        raise ValueError("SPI channel is not advertised")
    return SpiInfo.from_report(
        adapter.identity,
        channel,
        adapter.feature_report(0x40 + 2 * channel),
    )


def open_spi_channel(
    adapter: SpiHidAdapter,
    channel: int,
    expected_cs_high: int = 0,
) -> SpiChannel:
    """Create an SPI channel from a validated INFO snapshot."""
    info = read_spi_info(adapter, channel)
    return HidSpiChannel(adapter, info, expected_cs_high)


class HidSpiChannel:
    """Apply SPI configuration, clock, and exchange rules over HID."""

    def __init__(
        self,
        adapter: SpiHidAdapter,
        info: SpiInfo,
        expected_cs_high: int,
    ) -> None:
        if info.state not in (0, 3):
            raise UnsupportedOperationError("SPI channel is inhibited or resetting")
        self._adapter = adapter
        self._info = info
        self._expected_cs_high = expected_cs_high
        self.capabilities = info.capabilities
        self._transport = adapter.channel(
            0x41 + 2 * info.channel,
            info.capabilities.max_message_size,
            info.operation_ms,
        )

    def exchange(
        self,
        chip_select: int,
        mode: int,
        lsb_first: bool,
        cs_high: bool,
        speed_hz: int,
        write: bytes,
        read_length: int,
    ) -> SpiExchangeResult:
        with self._transport.operation():
            info = self._prepare_settings()
            clock = self._transport.exchange(
                lambda seq: SpiClock(
                    seq,
                    speed_hz,
                    info.capabilities.min_hz,
                    info.capabilities.max_hz,
                    info.clock_hz,
                )
            )
            if not isinstance(clock, tuple) or len(clock) != 2 or clock[0]:
                if isinstance(clock, tuple) and clock and clock[0]:
                    raise DeviceError(clock[0], 0)
                raise TransportError("invalid SPI clock response")
            self._transport.confirm_info(
                lambda: self._check_clock_info(clock[1])
            )
            self._info = read_spi_info(self._adapter, self._info.channel)
            result = self._transport.exchange(
                lambda seq: SpiExchange(
                    seq,
                    chip_select,
                    mode,
                    lsb_first,
                    cs_high,
                    False,
                    write,
                    read_length,
                    self._info.capabilities,
                )
            )
        if not isinstance(result, SpiTransferResult):
            raise TransportError("invalid SPI result type")
        if result.status:
            if result.status == 0x15:
                self.invalidate()
            raise DeviceError(result.status, result.write_count, result.read_data)
        return SpiExchangeResult(result.read_data, clock[1])

    def _prepare_settings(self) -> SpiInfo:
        info = self._info
        expected_word_delay = 0 if info.config_features & 0x10 else 0xFF
        if (
            info.capabilities.cs_high != self._expected_cs_high
            or info.settings != 0
            or info.post_transfer_delay_us != 0
            or info.word_delay_us != expected_word_delay
        ):
            response = self._transport.exchange(
                lambda seq: SpiConfiguration(
                    seq,
                    info,
                    self._expected_cs_high,
                    0,
                    0,
                    0,
                )
            )
            if not isinstance(response, int) or isinstance(response, bool):
                raise TransportError("invalid SPI configuration response")
            if response:
                raise DeviceError(response, 0)
            try:
                self._transport.confirm_info(
                    lambda: self._check_configuration(info)
                )
            except Exception:
                self.invalidate()
                raise
            self._info = read_spi_info(self._adapter, info.channel)
        else:
            verify_spidev_settings(info, self._expected_cs_high)
        return self._info

    def _check_configuration(self, previous: SpiInfo) -> None:
        info = read_spi_info(self._adapter, previous.channel)
        expected_word_delay = 0 if info.config_features & 0x10 else 0xFF
        if (
            info.session_id != previous.session_id
            or info.state != previous.state
            or info.capabilities.cs_high != self._expected_cs_high
            or info.settings != 0
            or info.post_transfer_delay_us != 0
            or info.word_delay_us != expected_word_delay
        ):
            raise TransportError("SPI INFO does not confirm the configuration")

    def _check_clock_info(self, clock_hz: int) -> None:
        info = read_spi_info(self._adapter, self._info.channel)
        if (
            info.session_id != self._info.session_id
            or info.state != 0
            or info.clock_hz != clock_hz
        ):
            raise TransportError("SPI INFO does not confirm the command")
        verify_spidev_settings(info, self._expected_cs_high)

    def invalidate(self) -> None:
        self._transport.invalidate()

    def close(self) -> None:
        return None
