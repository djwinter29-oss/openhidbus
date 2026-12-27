"""Serialized live-channel behavior with a report-level fake HID endpoint."""

from collections import deque
from dataclasses import replace

from openhidbus.i2c.info import I2cInfo
from openhidbus.protocol.hid import fragment_message
from openhidbus.protocol.identity import DeviceIdentity
from openhidbus.protocol.stream import StreamHeader
from openhidbus.spi.info import SpiInfo
from openhidbus.transport.hidapi.channels import HidChannels
from tests.protocol.fixtures import (
    identity_report,
    i2c_info_report,
    spi_info_report,
)


class ReportAdapter:
    def __init__(self, i2c_info=None, spi_info=None):
        self.i2c_infos = {0: i2c_info} if i2c_info else {}
        self.spi_infos = {0: spi_info} if spi_info else {}
        self.responses = deque()
        self.commands = []
        self._session_failed = False

    def _write_report(self, report):
        report_id = report[0]
        message = report[4:4 + report[3]]
        request = StreamHeader.decode(message)
        self.commands.append(request.cmd)

        payload = b""
        write_count = read_count = 0
        if request.cmd == 0x21:
            rate = int.from_bytes(message[10:14], "little")
            self.i2c_infos[0] = replace(
                self.i2c_infos[0], state=0, clock_hz=rate
            )
            payload = rate.to_bytes(4, "little")
        elif request.cmd == 0x43:
            info = self.spi_infos[0]
            config = message[10:15]
            self.spi_infos[0] = replace(
                info,
                capabilities=replace(info.capabilities, cs_high=config[0]),
                settings=config[1],
                post_transfer_delay_us=int.from_bytes(config[2:4], "little"),
                word_delay_us=config[4],
            )
            payload = config
        elif request.cmd == 0x41:
            rate = int.from_bytes(message[10:14], "little")
            self.spi_infos[0] = replace(
                self.spi_infos[0], state=0, clock_hz=rate
            )
            payload = rate.to_bytes(4, "little")
        elif request.cmd == 0x20:
            write_count = request.write_count
            read_count = request.read_count
            payload = bytes(read_count)
        elif request.cmd == 0x40:
            write_count = request.write_count
            read_count = request.read_count
            payload = bytes((0xA5,)) * read_count
        else:
            raise AssertionError(f"unexpected command 0x{request.cmd:02x}")

        response = StreamHeader(
            request.seq,
            request.cmd,
            0,
            write_count,
            read_count,
            request.target,
        ).encode() + payload
        info = (
            self.i2c_infos[(report_id - 0x21) // 2]
            if report_id < 0x40
            else self.spi_infos[(report_id - 0x41) // 2]
        )
        self.responses.extend(
            fragment_message(report_id, response, info.capabilities.max_message_size)
        )
        return len(report)

    def _read_report(self, size, timeout_ms):
        assert size == 64
        assert timeout_ms > 0
        return self.responses.popleft()

    def _boottime(self):
        return 0.0

    def _read_i2c_or_spi_info(self, family, channel):
        return (self.i2c_infos if family == "i2c" else self.spi_infos)[channel]

    def i2c_info(self, channel):
        return self.i2c_infos[channel]

    def spi_info(self, channel):
        return self.spi_infos[channel]


def _identity():
    return DeviceIdentity.from_report(identity_report())


def test_i2c_first_use_sets_and_verifies_clock_before_single_transfer():
    info = I2cInfo.from_report(_identity(), 0, i2c_info_report())
    adapter = ReportAdapter(i2c_info=info)
    channels = HidChannels(adapter, {0: info}, {}, 0)

    result = channels.i2c_channel(0).transfer(0x50, b"\x10", 0)

    assert result == b""
    assert adapter.commands == [0x21, 0x20]
    assert adapter.i2c_infos[0].state == 0
    assert adapter.i2c_infos[0].clock_hz == 100_000
    assert not adapter._session_failed


def test_spi_first_use_configures_clock_and_keeps_exchange_single():
    info = SpiInfo.from_report(_identity(), 0, spi_info_report())
    adapter = ReportAdapter(spi_info=info)
    channels = HidChannels(adapter, {}, {0: info}, 0)

    result = channels.spi_channel(0).exchange(
        0, 0, False, False, 1_000_000, b"\x9f", 1
    )

    assert result.data == b"\xa5"
    assert result.clock_hz == 1_000_000
    assert adapter.commands == [0x43, 0x41, 0x40]
    assert adapter.spi_infos[0].state == 0
    assert adapter.spi_infos[0].settings == 0
    assert not adapter._session_failed
