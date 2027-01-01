# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

from openhidbus import SpiCapabilities, SpiExchangeResult


class FakeSpiChannel:
    def __init__(self, *, caps=None):
        self.capabilities = caps or SpiCapabilities(
            max_write=8,
            max_read=8,
            max_exchange=8,
            max_message_size=19,
            min_hz=100_000,
            max_hz=1_000_000,
            modes=0b1011,
            cs_count=2,
            cs_high=0b10,
            lsb_first=True,
        )
        self.board_polarity_mask = self.capabilities.cs_high
        self.calls = []
        self.closed = 0
        self.invalidated = 0
        self.response = None
        self.current_clock_hz = 100_000

    def exchange(
        self,
        chip_select,
        mode,
        lsb_first,
        cs_high,
        speed_hz,
        write,
        read_length,
        *,
        half_duplex=False,
        fill=0,
        settings=None,
    ):
        self.calls.append((chip_select, mode, lsb_first, cs_high, speed_hz, write, read_length))
        if isinstance(self.response, Exception):
            raise self.response
        if self.response is not None:
            return self.response
        clock_hz = self.current_clock_hz if speed_hz is None else speed_hz
        return SpiExchangeResult(bytes(range(read_length)), min(clock_hz, self.capabilities.max_hz))

    def invalidate(self):
        self.invalidated += 1

    def close(self):
        self.closed += 1
