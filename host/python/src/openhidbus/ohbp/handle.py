# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2027 Ji Dong

"""The OHBP operation surface of an already-opened adapter."""

from abc import ABC, abstractmethod

from openhidbus.errors import NotFoundError, _cleanup_preserving_error


class AdapterHandle(ABC):
    """Opened adapter protocol handle; discovery belongs to ``open_adapter()``.

    Report mapping and the six protocol operations live here. The opened
    implementation supplies shared I/O and connection lifetime. Adapter Feature
    contents are opaque here; the adapter layer interprets them.
    """

    def __init__(
        self,
        i2c_reports: tuple[tuple[int, int], ...],
        spi_reports: tuple[tuple[int, int], ...],
    ) -> None:
        if not isinstance(i2c_reports, tuple) or not isinstance(spi_reports, tuple):
            raise ValueError("channel report mappings must be tuples")
        seen = {0x01, 0x02}
        for pair in i2c_reports + spi_reports:
            if (
                not isinstance(pair, tuple)
                or len(pair) != 2
                or any(
                    type(report_id) is not int or not 1 <= report_id <= 0xFF for report_id in pair
                )
                or pair[0] == pair[1]
                or any(report_id in seen for report_id in pair)
            ):
                raise ValueError("invalid or conflicting channel report mapping")
            seen.update(pair)
        self._i2c_reports = i2c_reports
        self._spi_reports = spi_reports

    def read_adapter_feature(self) -> bytes:
        """Read the fixed adapter Feature report, including its report ID."""
        return self._read_feature(0x01)

    def write_adapter_feature(self, payload: bytes) -> object:
        """Write opaque adapter Feature bytes and return the transport result."""
        if not isinstance(payload, bytes) or len(payload) != 63:
            raise ValueError("adapter Feature payload must contain 63 bytes")
        return self._write_feature(0x02, payload)

    def read_i2c_channel_feature(self, channel: int, *, diagnostic: bool = False) -> bytes:
        """Read an advertised I2C channel's canonical INFO Feature report."""
        return self._read_channel_feature(channel, spi=False, diagnostic=diagnostic)

    def read_spi_channel_feature(self, channel: int, *, diagnostic: bool = False) -> bytes:
        """Read an advertised SPI channel's canonical INFO Feature report."""
        return self._read_channel_feature(channel, spi=True, diagnostic=diagnostic)

    def send_i2c_channel(self, channel: int, command_stream: bytes) -> bytes:
        """Send I2C command bytes and wait for a response; never retry."""
        return self._send_channel(channel, command_stream, spi=False)

    def send_spi_channel(self, channel: int, command_stream: bytes) -> bytes:
        """Send SPI command bytes and wait for a response; never retry."""
        return self._send_channel(channel, command_stream, spi=True)

    def _channel_report_ids(self, channel: int, *, spi: bool) -> tuple[int, int]:
        kind = "SPI" if spi else "I2C"
        if type(channel) is not int or channel < 0:
            raise ValueError(f"invalid {kind} channel")
        ids = self._spi_reports if spi else self._i2c_reports
        if channel >= len(ids):
            raise NotFoundError(f"{kind} channel is not advertised")
        return ids[channel]

    def _read_channel_feature(self, channel: int, *, spi: bool, diagnostic: bool) -> bytes:
        report_id = self._channel_report_ids(channel, spi=spi)[0]
        if not isinstance(diagnostic, bool):
            raise ValueError("diagnostic must be a boolean")
        return self._read_feature(report_id, diagnostic=diagnostic)

    def _send_channel(self, channel: int, command_stream: bytes, *, spi: bool) -> bytes:
        if not isinstance(command_stream, bytes):
            raise ValueError("command_stream must be bytes")
        report_id = self._channel_report_ids(channel, spi=spi)[1]
        return self._exchange_stream(report_id, command_stream)

    @abstractmethod
    def _read_feature(self, report_id: int, *, diagnostic: bool = False) -> bytes: ...

    @abstractmethod
    def _write_feature(self, report_id: int, payload: bytes) -> object: ...

    @abstractmethod
    def _exchange_stream(self, report_id: int, command_stream: bytes) -> bytes: ...

    @abstractmethod
    def close(self, *, native_wait_timeout: float | None = None) -> None: ...

    def __enter__(self) -> "AdapterHandle":
        return self

    def __exit__(self, exc_type: object, exc: BaseException | None, traceback: object) -> None:
        _cleanup_preserving_error(self.close, exc)
