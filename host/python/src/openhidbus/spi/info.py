"""Decode and validate OHBP v1 SPI INFO Feature reports."""

import struct
from dataclasses import dataclass

from openhidbus.errors import SessionMismatchError
from openhidbus.spi.capabilities import SpiCapabilities
from openhidbus.transport.protocol import DeviceIdentity


@dataclass(frozen=True)
class SpiInfo:
    """One validated, coherent SPI channel INFO snapshot."""

    channel: int
    state: int
    capabilities: SpiCapabilities
    clock_hz: int
    operation_ms: int
    session_id: int
    config_features: int
    settings: int
    word_delay_us: int
    post_transfer_delay_us: int
    counters: tuple[int, ...]

    @classmethod
    def from_report(
        cls, identity: DeviceIdentity, channel: int, report: bytes
    ) -> "SpiInfo":
        if (
            not isinstance(channel, int)
            or isinstance(channel, bool)
            or not 0 <= channel < min(identity.spi_count, 16)
        ):
            raise ValueError("SPI channel is not advertised")
        if len(report) != 64 or report[0] != 0x40 + 2 * channel:
            raise ValueError("invalid SPI INFO report length or ID")

        state, features, config_features = report[1:4]
        if (
            state > 3
            or features & 0x0E
            or config_features & 0xE0
            or report[30] & 0xFC
            or any(report[52:])
        ):
            raise ValueError("invalid SPI INFO fields")

        session_id, max_message = struct.unpack_from("<HH", report, 4)
        clock_hz, min_hz, max_hz = struct.unpack_from("<III", report, 8)
        max_write, max_read, max_exchange, operation_ms = struct.unpack_from(
            "<HHHH", report, 20
        )
        cs_count, cs_high, settings, word_delay_us = report[28:32]
        post_transfer_delay_us = struct.unpack_from("<H", report, 32)[0]
        controls = struct.unpack_from("<H", report, 34)[0]
        transactions, tx_bytes, rx_bytes = struct.unpack_from(
            "<III", report, 36
        )
        faults, discards = struct.unpack_from("<HH", report, 48)
        counters = (controls, faults, transactions, tx_bytes, rx_bytes, discards)

        modes = (features >> 4) & 0x0F
        if (
            not session_id
            or not operation_ms
            or not 15 <= max_message <= 1022
            or not modes
            or not 1 <= cs_count <= 8
            or cs_high >= 1 << cs_count
            or (
                settings & 0x01 != 0
                and config_features & 0x02 == 0
            )
            or (
                settings & 0x02 != 0
                and config_features & 0x04 == 0
            )
            or (
                config_features & 0x08 == 0
                and post_transfer_delay_us != 0
            )
            or (
                config_features & 0x10 != 0
                and word_delay_us == 0xFF
            )
            or (
                config_features & 0x10 == 0
                and word_delay_us != 0xFF
            )
            or not 0 < min_hz <= clock_hz <= max_hz
        ):
            raise ValueError("invalid SPI INFO limits or configuration")

        capabilities = SpiCapabilities(
            max_write,
            max_read,
            max_exchange,
            max_message,
            min_hz,
            max_hz,
            modes,
            cs_count,
            cs_high,
            bool(features & 0x01),
        )
        max_bytes = min(max_exchange, max_write + max_read)
        word_delay = word_delay_us if config_features & 0x10 else 0
        required_time = (
            8_000_000 * max_bytes
            + (
                post_transfer_delay_us
                + (max_bytes - 1) * word_delay
            )
            * min_hz
        )
        if operation_ms * 1000 * min_hz < required_time:
            raise ValueError("SPI INFO limits and delays exceed operation time")

        if session_id != identity.session_id:
            raise SessionMismatchError(
                "SPI INFO session does not match Device Identity"
            )

        return cls(
            channel,
            state,
            capabilities,
            clock_hz,
            operation_ms,
            session_id,
            config_features,
            settings,
            word_delay_us,
            post_transfer_delay_us,
            counters,
        )
