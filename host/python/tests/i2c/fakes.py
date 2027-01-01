# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Hardware-free I²C channel test double."""

from openhidbus import I2cCapabilities, I2cTransferResult


class FakeI2cChannel:
    def __init__(
        self,
        *,
        write_read=True,
        probe=True,
        count_prefixed_read=False,
        read_direction_probe=False,
        max_read=32,
    ):
        self.capabilities = I2cCapabilities(
            32,
            max_read,
            10 + max(32, max_read),
            write_read,
            probe,
            count_prefixed_read,
            read_direction_probe,
        )
        self.calls = []
        self.rates = []
        self.closed = 0
        self.invalidated = 0
        self.response = None
        self.counted_response = None
        self.read_probe_response = None
        self.write_probe_response = None

    def transfer(self, address, write, read_length, *, rate_hz=None):
        self.calls.append((address, write, read_length))
        self.rates.append(rate_hz)
        if isinstance(self.response, Exception):
            raise self.response
        return bytes(range(read_length)) if self.response is None else self.response

    def transfer_counted(self, address, write, max_read_count, *, rate_hz=None):
        self.calls.append(("counted", address, write, max_read_count))
        self.rates.append(rate_hz)
        if isinstance(self.counted_response, Exception):
            raise self.counted_response
        if self.counted_response is not None:
            return self.counted_response
        return I2cTransferResult(0, len(write), b"\x03\x10\x20\x30")

    def probe_read(self, address, *, rate_hz=None):
        self.calls.append(("read_probe", address))
        self.rates.append(rate_hz)
        if isinstance(self.read_probe_response, Exception):
            raise self.read_probe_response
        if self.read_probe_response is not None:
            return self.read_probe_response
        return I2cTransferResult(0, 0, b"")

    def probe_write(self, address, *, rate_hz=None):
        self.calls.append(("write_probe", address))
        self.rates.append(rate_hz)
        if isinstance(self.write_probe_response, Exception):
            raise self.write_probe_response
        if self.write_probe_response is not None:
            return self.write_probe_response
        return I2cTransferResult(0, 0, b"")

    def close(self):
        self.closed += 1

    def invalidate(self):
        self.invalidated += 1
