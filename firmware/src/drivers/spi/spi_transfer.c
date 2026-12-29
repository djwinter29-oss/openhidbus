// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "spi_transfer.h"

ohbp_spi_transfer_result_t ohbp_spi_transfer_result(
    int transferred, uint16_t clock_count, uint16_t write_count,
    uint16_t read_count, bool half_duplex)
{
    if (transferred != clock_count) {
        return (ohbp_spi_transfer_result_t){0x15, write_count ? 0xffffu : 0, 0, 0};
    }

    uint16_t offset = half_duplex && write_count && read_count ? write_count : 0;
    return (ohbp_spi_transfer_result_t){0, write_count, read_count, offset};
}
