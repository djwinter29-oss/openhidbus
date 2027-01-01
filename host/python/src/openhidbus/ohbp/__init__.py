# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
"""OHBP opened-adapter protocol API.

``AdapterHandle`` exposes typed identity, reset-status and channel INFO reads,
OHBP I2C/SPI channel handles, and canonical byte-oriented report operations.
OHBP owns wire codecs and protocol execution. Obtain an opened handle through
``openhidbus.open_adapter()``; device selection and adapter-wide reset
authorization/re-identification remain in adapter control.
"""

from openhidbus.ohbp.handle import AdapterHandle
from openhidbus.ohbp.i2c_address import I2cAddress
from openhidbus.ohbp.i2c_info import I2cCapabilities, I2cInfo
from openhidbus.ohbp.reports import DeviceIdentity, SystemStatus
from openhidbus.ohbp.spi_info import SpiCapabilities, SpiInfo

__all__ = [
    "AdapterHandle",
    "I2cAddress",
    "DeviceIdentity",
    "SystemStatus",
    "I2cCapabilities",
    "I2cInfo",
    "SpiCapabilities",
    "SpiInfo",
]
