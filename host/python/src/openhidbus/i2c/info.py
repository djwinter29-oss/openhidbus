# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Validated I²C INFO snapshots and channel capabilities."""

import struct
from dataclasses import dataclass

from openhidbus.codecs import DeviceIdentity
from openhidbus.errors import SessionMismatchError


@dataclass(frozen=True)
class I2cCapabilities:
    """Validated transfer limits and supported optional operations."""

    max_write: int
    max_read: int
    max_message_size: int
    write_read: bool = False
    probe: bool = False
    count_prefixed_read: bool = False
    read_direction_probe: bool = False
    ten_bit: bool = False

    def __post_init__(self) -> None:
        limits = (self.max_write, self.max_read, self.max_message_size)
        if any(
            not isinstance(value, int) or isinstance(value, bool)
            for value in limits
        ):
            raise ValueError("I2C capability limits must be integers")
        if any(
            not isinstance(value, bool)
            for value in (
                self.write_read,
                self.probe,
                self.count_prefixed_read,
                self.read_direction_probe,
                self.ten_bit,
            )
        ):
            raise ValueError("I2C capability flags must be booleans")
        if not 14 <= self.max_message_size <= 1022:
            raise ValueError("invalid maximum message size")
        if not 1 <= self.max_write <= self.max_message_size - 10:
            raise ValueError("invalid maximum write length")
        if not 1 <= self.max_read <= self.max_message_size - 10:
            raise ValueError("invalid maximum read length")


@dataclass(frozen=True)
class I2cInfo:
    """One validated, coherent I²C channel INFO snapshot."""

    channel: int
    state: int
    capabilities: I2cCapabilities
    clock_hz: int
    stretch_ms: int
    operation_ms: int
    counters: tuple[int, ...]
    session_id: int

    @property
    def ten_bit(self) -> bool:
        return self.capabilities.ten_bit

    @classmethod
    def from_report(cls, identity: DeviceIdentity, channel: int, report: bytes) -> "I2cInfo":
        if (
            not isinstance(channel, int)
            or isinstance(channel, bool)
            or not 0 <= channel < min(identity.i2c_count, 16)
        ):
            raise ValueError("I2C channel is not advertised")
        if len(report) != 64 or report[0] != 0x20 + 2 * channel:
            raise ValueError("invalid I2C INFO report length or ID")
        state, features, topology = report[1:4]
        if features & 0xE0 or state > 3 or topology != 1 or any(report[38:]):
            raise ValueError("invalid I2C INFO fields")
        session_id, max_message = struct.unpack_from("<HH", report, 4)
        clock_hz = struct.unpack_from("<I", report, 8)[0]
        max_write, max_read, stretch_ms, operation_ms = struct.unpack_from(
            "<HHHH", report, 12
        )
        controls, faults = struct.unpack_from("<HH", report, 20)
        transactions, tx_bytes, rx_bytes = struct.unpack_from("<III", report, 24)
        discards = struct.unpack_from("<H", report, 36)[0]
        counters = (
            controls, faults, transactions, tx_bytes, rx_bytes, discards
        )
        limits = I2cCapabilities(
            max_write,
            max_read,
            max_message,
            write_read=bool(features & 0x02),
            probe=bool(features & 0x04),
            count_prefixed_read=bool(features & 0x08),
            read_direction_probe=bool(features & 0x10),
            ten_bit=bool(features & 0x01),
        )
        if (
            not session_id
            or not operation_ms
            or stretch_ms > operation_ms
            or not 1 <= clock_hz <= 1_000_000
            or limits.count_prefixed_read and max_read < 2
        ):
            raise ValueError("invalid I2C INFO timing or session")
        ten_bit = limits.ten_bit
        single_address_bytes = 2 if ten_bit else 1
        read_address_bytes = 3 if ten_bit else 1
        write_cost = 9 * (max_write + single_address_bytes) + 2
        read_cost = 9 * (max_read + read_address_bytes) + (3 if ten_bit else 2)
        costs = [write_cost, read_cost]
        if limits.write_read:
            costs.append(
                9 * (max_write + max_read + (3 if ten_bit else 2)) + 3
            )
        if limits.probe:
            costs.append(9 * single_address_bytes + 2)
        if limits.read_direction_probe:
            costs.append(9 + 2)
        if limits.count_prefixed_read:
            counted_read = min(256, max_read)
            costs.append(
                9 * (counted_read + read_address_bytes)
                + (3 if ten_bit else 2)
            )
            if limits.write_read:
                costs.append(
                    9
                    * (
                        max_write
                        + counted_read
                        + (3 if ten_bit else 2)
                    )
                    + 3
                )
        if operation_ms * clock_hz < 1000 * max(costs):
            raise ValueError("I2C INFO limits cannot fit within operation time")
        if session_id != identity.session_id:
            raise SessionMismatchError(
                "I2C INFO session does not match Device Identity"
            )
        return cls(
            channel, state, limits, clock_hz, stretch_ms,
            operation_ms, counters, session_id,
        )
