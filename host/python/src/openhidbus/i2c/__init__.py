# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""SMBus-style compatibility wrapper and I2C message objects."""

from openhidbus.i2c.message import I2cMessage
from openhidbus.i2c.smbus import SMBus

i2c_msg = I2cMessage

__all__ = [
    "I2cMessage",
    "SMBus",
    "i2c_msg",
]
