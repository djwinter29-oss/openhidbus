# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
# Copyright (c) 2027 Ji Dong

"""OHBP I²C channel interface and verified clock results."""

from dataclasses import dataclass
from typing import Protocol

from openhidbus._channels import ChannelResetAuthorization, ChannelResetResult
from openhidbus.ohbp.i2c_address import I2cAddress
from openhidbus.ohbp.i2c_commands import I2cTransferResult
from openhidbus.ohbp.i2c_info import I2cCapabilities, I2cInfo


@dataclass(frozen=True)
class I2cClockResult:
    """Successful peer clock result and its verified INFO snapshot."""

    status: int
    accepted_rate_hz: int
    info: I2cInfo


class I2cChannel(Protocol):
    """A prepared channel handle supplied by a host adapter.

    Implementations must serialize shared-channel operations, validate and
    correlate responses, invalidate unsafe sessions and never retry uncertain
    operations. Raise DeviceError only for a valid peer response and
    UnsupportedOperationError only if no bus transfer was submitted. Honor
    peer-reported inhibited states before allowing subsequent operations.
    This handle does not reserve the physical bus from external users.
    """

    @property
    def capabilities(self) -> I2cCapabilities: ...

    def read_info(self) -> I2cInfo: ...

    def set_clock(self, rate_hz: int) -> I2cClockResult:
        """Set and verify a clock without reserving it for later calls."""
        ...

    def reset(self, authorization: ChannelResetAuthorization) -> ChannelResetResult: ...

    def transfer(
        self,
        address: int | I2cAddress,
        write: bytes,
        read_length: int,
        *,
        rate_hz: int | None = None,
    ) -> bytes: ...

    def transfer_counted(
        self,
        address: int | I2cAddress,
        write: bytes,
        max_read_count: int,
        *,
        rate_hz: int | None = None,
    ) -> I2cTransferResult: ...

    def probe_write(
        self, address: int | I2cAddress, *, rate_hz: int | None = None
    ) -> I2cTransferResult: ...

    def probe_read(
        self, address: int | I2cAddress, *, rate_hz: int | None = None
    ) -> I2cTransferResult: ...

    def invalidate(self) -> None:
        """Invalidate outstanding work on the channel."""
        ...

    def close(self) -> None: ...
