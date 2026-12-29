// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#ifndef OPENHIDBUS_SPI_TRANSFER_H
#define OPENHIDBUS_SPI_TRANSFER_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint8_t status;
    uint16_t write_count;
    uint16_t read_count;
    uint16_t read_offset;
} ohbp_spi_transfer_result_t;

ohbp_spi_transfer_result_t ohbp_spi_transfer_result(
    int transferred, uint16_t clock_count, uint16_t write_count,
    uint16_t read_count, bool half_duplex);

#endif
