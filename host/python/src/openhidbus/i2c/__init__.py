# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""I²C channel abstractions and SMBus-style API."""

from openhidbus.i2c.channel import I2cChannel, I2cClockResult
from openhidbus.i2c.commands import I2cClock, I2cTransfer, I2cTransferResult
from openhidbus.i2c.host_channel import (
    HidI2cChannel,
    I2cHidAdapter,
    open_i2c_channel,
    read_i2c_info,
)
from openhidbus.i2c.info import I2cCapabilities, I2cInfo
from openhidbus.i2c.message import I2cMessage
from openhidbus.i2c.smbus import SMBus
from openhidbus.i2c.validation import I2cAddress

i2c_msg = I2cMessage

__all__ = [
    "I2cAddress",
    "I2cCapabilities",
    "I2cChannel",
    "I2cClock",
    "I2cClockResult",
    "HidI2cChannel",
    "I2cHidAdapter",
    "I2cInfo",
    "I2cMessage",
    "I2cTransfer",
    "I2cTransferResult",
    "SMBus",
    "open_i2c_channel",
    "read_i2c_info",
    "i2c_msg",
]
