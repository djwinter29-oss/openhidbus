// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#ifndef OHBP_PLATFORM_SPI_BUS_H
#define OHBP_PLATFORM_SPI_BUS_H

#include <stdint.h>

/* Board binding for the SPI channel controller and chip selects. */

/* Initialize, or reinitialize after a channel reset, the controller and pins.
 * Every chip select is driven inactive. */
void ohbp_spi_bus_init(uint32_t clock_hz);
/* Program the highest controller rate at or below clock_hz; returns it. */
uint32_t ohbp_spi_bus_set_clock(uint32_t clock_hz);
/* Rate that ohbp_spi_bus_set_clock() would select for ceiling_hz. */
uint32_t ohbp_spi_bus_selected_clock(uint32_t ceiling_hz);
/* Full-duplex MSB-first exchange of count bytes with one active-low select
 * asserted. Returns the controller-reported byte count. */
int ohbp_spi_bus_exchange(uint8_t select, uint8_t mode, const uint8_t *tx,
                          uint8_t *rx, uint16_t count);

#endif
