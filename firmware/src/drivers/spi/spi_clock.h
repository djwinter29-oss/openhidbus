// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#ifndef OPENHIDBUS_SPI_CLOCK_H
#define OPENHIDBUS_SPI_CLOCK_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint32_t hz;
    uint16_t prescale;
    uint16_t postdiv;
} ohbp_spi_clock_t;

bool ohbp_spi_select_clock(uint32_t source_hz, uint32_t ceiling_hz,
                           ohbp_spi_clock_t *clock);

#endif
