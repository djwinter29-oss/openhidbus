"""Decode and validate OHBP v1 I²C INFO Feature reports."""

import struct
from dataclasses import dataclass

from ...i2c.capabilities import I2cCapabilities
from ..identity import DeviceIdentity


@dataclass(frozen=True)
class I2cInfo:
    """One validated, coherent I²C channel INFO snapshot."""

    channel: int
    ten_bit: bool
    state: int
    capabilities: I2cCapabilities
    clock_hz: int
    stretch_ms: int
    operation_ms: int
    counters: tuple[int, ...]
    session_id: int

    @classmethod
    def from_report(cls, identity: DeviceIdentity, channel: int, report: bytes) -> "I2cInfo":
        if not isinstance(channel, int) or isinstance(channel, bool) or not 0 <= channel < min(identity.i2c_count, 16):
            raise ValueError("I2C channel is not advertised")
        if len(report) != 64 or report[0] != 0x20 + 2 * channel:
            raise ValueError("invalid I2C INFO report length or ID")
        features, state, topology = report[1:4]
        if features & 0xF8 or state > 3 or topology != 1 or any(report[50:]):
            raise ValueError("invalid I2C INFO fields")
        max_write, max_read, max_message = struct.unpack_from("<HHH", report, 4)
        clock_hz, stretch_ms, operation_ms = struct.unpack_from("<IHH", report, 10)
        counters = struct.unpack_from("<7I", report, 18)
        session_id = struct.unpack_from("<I", report, 46)[0]
        limits = I2cCapabilities(
            max_write, max_read, max_message, bool(features & 2), bool(features & 4)
        )
        if not session_id or not operation_ms or stretch_ms > operation_ms or not 1 <= clock_hz <= 1_000_000:
            raise ValueError("invalid I2C INFO timing or session")
        ten_bit = bool(features & 1)
        write_cost = 9 * (max_write + (2 if ten_bit else 1)) + 2
        read_cost = 9 * (max_read + (3 if ten_bit else 1)) + (3 if ten_bit else 2)
        combined_cost = (
            9 * (max_write + max_read + (3 if ten_bit else 2)) + 3
            if limits.write_read else 0
        )
        if operation_ms * clock_hz < 1000 * max(write_cost, read_cost, combined_cost):
            raise ValueError("I2C INFO limits cannot fit within operation time")
        return cls(
            channel, ten_bit, state, limits, clock_hz, stretch_ms,
            operation_ms, counters, session_id,
        )
