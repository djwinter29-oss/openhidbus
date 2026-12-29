// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#ifndef OPENHIDBUS_PLATFORM_BOARD_H
#define OPENHIDBUS_PLATFORM_BOARD_H

#include <stdint.h>

void ohbp_board_init(void);
void ohbp_board_i2c_init(uint32_t clock_hz);
uint32_t ohbp_board_i2c_set_baudrate(uint32_t clock_hz);
void ohbp_board_spi_init(uint32_t clock_hz);
uint32_t ohbp_board_spi_set_baudrate(uint32_t clock_hz);
uint32_t ohbp_board_spi_selected_baudrate(uint32_t ceiling_hz);

#endif
