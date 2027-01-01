# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong
"""OHBP opened-adapter protocol API.

``AdapterHandle`` exposes:
    read_adapter_feature(), write_adapter_feature(payload)
    read_i2c_channel_feature(channel), send_i2c_channel(channel, command_stream)
    read_spi_channel_feature(channel), send_spi_channel(channel, command_stream)

Obtain an opened handle through ``openhidbus.open_adapter()``. Discovery,
connection execution and recovery stay in the higher layer. Common wire
codecs and descriptor parsing live in the separate implementation modules.
"""

from openhidbus.ohbp.handle import AdapterHandle

__all__ = [
    "AdapterHandle",
]
