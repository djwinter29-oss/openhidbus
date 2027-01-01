# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Report-level fake endpoint shared by channel and session tests."""

from collections import deque
from dataclasses import replace
from time import monotonic, sleep
from types import SimpleNamespace

from openhidbus._channels import HidChannels
from openhidbus.ohbp import Adapter
from openhidbus.ohbp.codec import StreamHeader, fragment_message
from openhidbus.ohbp.reports import DeviceIdentity
from tests.fixtures import i2c_info_report, identity_report, spi_info_report


class ReportAdapter(Adapter):
    def __init__(self, i2c_info=None, spi_info=None):
        self.i2c_infos = self._i2c_infos = {0: i2c_info} if i2c_info else {}
        self.spi_infos = self._spi_infos = {0: spi_info} if spi_info else {}
        self.responses = deque()
        self.commands = []
        self.feature_reads = []
        self.reset_status = 0
        super().__init__(
            SimpleNamespace(identity=_identity(), complete_discovery=lambda **kwargs: None)
        )
        self._channels = HidChannels(
            self,
            supports_output_input_initiation_ordering=True,
            supports_clean_traffic_boundary=True,
        )

    def channel(self, report_id, max_message_size, operation_ms):
        return self._channels.channel(report_id, max_message_size, operation_ms)

    _channel = channel

    def _existing_channel(self, report_id):
        return self._channels.existing_channel(report_id)

    def _fail_identity(self, error):
        self._channels._fail_session(error)

    def _read_feature(self, report_id, *, diagnostic=False):
        read = self.diagnostic_feature_report if diagnostic else self.feature_report
        return read(report_id)

    def _write_feature(self, report_id, payload):
        raise NotImplementedError("fake endpoint does not support adapter writes")

    def _exchange_stream(self, report_id, command_stream):
        raise NotImplementedError("fake endpoint uses typed channel operations")

    def close(self, *, native_wait_timeout=None):
        pass

    def _read_i2c_channel_feature(self, channel, *, diagnostic=False):
        read = self.diagnostic_feature_report if diagnostic else self.feature_report
        return read(self.identity.i2c_report_ids()[channel][0])

    def _read_spi_channel_feature(self, channel, *, diagnostic=False):
        read = self.diagnostic_feature_report if diagnostic else self.feature_report
        return read(self.identity.spi_report_ids()[channel][0])

    def feature_report(self, report_id):
        self.feature_reads.append(report_id)
        if report_id < 0x40:
            channel = (report_id - 0x20) // 2
            info = self.i2c_infos[channel]
            report = bytearray(i2c_info_report())
            report[0] = 0x20 + 2 * channel
            report[1] = info.state
            report[2] = (report[2] & ~1) | int(info.ten_bit)
            report[8:12] = info.clock_hz.to_bytes(4, "little")
            report[16:18] = info.stretch_ms.to_bytes(2, "little")
            return bytes(report)
        channel = (report_id - 0x40) // 2
        info = self.spi_infos[channel]
        report = bytearray(spi_info_report())
        report[0] = 0x40 + 2 * channel
        report[1] = info.state
        report[3] = info.config_features
        report[8:12] = info.clock_hz.to_bytes(4, "little")
        report[29:34] = bytes(
            (
                info.capabilities.cs_high,
                info.settings,
                info.word_delay_us,
                *info.post_transfer_delay_us.to_bytes(2, "little"),
            )
        )
        return bytes(report)

    def _write_report(self, report):
        report_id = report[0]
        message = report[4 : 4 + report[3]]
        request = StreamHeader.decode(message)
        self.commands.append(request.cmd)

        payload = b""
        status = 0
        write_count = read_count = 0
        if request.cmd in (0x22, 0x42) and self.reset_status:
            status = self.reset_status
        elif request.cmd == 0x21:
            rate = int.from_bytes(message[10:14], "little")
            self.i2c_infos[0] = replace(self.i2c_infos[0], state=0, clock_hz=rate)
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
            self.spi_infos[0] = replace(self.spi_infos[0], state=0, clock_hz=rate)
            payload = rate.to_bytes(4, "little")
        elif request.cmd == 0x20:
            write_count = request.write_count
            read_count = request.read_count
            payload = bytes(read_count)
        elif request.cmd == 0x22:
            self.i2c_infos[(report_id - 0x21) // 2] = replace(
                self.i2c_infos[(report_id - 0x21) // 2], state=0
            )
        elif request.cmd == 0x40:
            write_count = request.write_count
            read_count = request.read_count
            payload = bytes((0xA5,)) * read_count
        elif request.cmd == 0x42:
            self.spi_infos[(report_id - 0x41) // 2] = replace(
                self.spi_infos[(report_id - 0x41) // 2], state=0
            )
        else:
            raise AssertionError(f"unexpected command 0x{request.cmd:02x}")

        response = (
            StreamHeader(
                request.seq,
                request.cmd,
                status,
                write_count,
                read_count,
                request.target,
            ).encode()
            + payload
        )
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

    def _write_report_with_deadline(self, report, deadline, *, on_start=None):
        if on_start is not None:
            on_start()
        return self._write_report(report)

    def _read_report_with_deadline(self, size, timeout_ms, deadline):
        return self._read_report(size, timeout_ms)

    def diagnostic_feature_report(self, report_id):
        return self.feature_report(report_id)

    def _boottime(self):
        return 0.0

    def wait_for_pending_handoff(self, timeout=2.0):
        """Block a read until another thread's END handoff waits for it."""
        deadline = monotonic() + timeout
        while not self._channels._handoff_pending:
            assert monotonic() < deadline, "no END handoff waited for the read"
            sleep(0.001)


def _identity():
    return DeviceIdentity.from_report(identity_report())
