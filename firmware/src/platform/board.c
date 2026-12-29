// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "platform/board.h"

#include "config/capabilities.h"
#include "platform/i2c_bus.h"
#include "platform/spi_bus.h"

void ohbp_board_init(void)
{
    ohbp_i2c_bus_init(OHBP_I2C_DEFAULT_CLOCK_HZ);
    ohbp_spi_bus_init(OHBP_SPI_DEFAULT_CLOCK_HZ);
}
