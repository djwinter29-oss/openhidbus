// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "platform/board.h"

#include "config/board.h"
#include "hardware/i2c.h"
#include "hardware/spi.h"
#include "pico/stdlib.h"

void ohbp_board_i2c_init(uint32_t clock_hz)
{
    i2c_init(i2c0, clock_hz);
    gpio_set_function(OHBP_I2C_SDA_PIN, GPIO_FUNC_I2C);
    gpio_set_function(OHBP_I2C_SCL_PIN, GPIO_FUNC_I2C);
    gpio_pull_up(OHBP_I2C_SDA_PIN);
    gpio_pull_up(OHBP_I2C_SCL_PIN);
}

uint32_t ohbp_board_i2c_set_baudrate(uint32_t clock_hz)
{
    return i2c_set_baudrate(i2c0, clock_hz);
}

void ohbp_board_spi_init(uint32_t clock_hz)
{
    spi_init(spi0, clock_hz);
    gpio_set_function(OHBP_SPI_RX_PIN, GPIO_FUNC_SPI);
    gpio_set_function(OHBP_SPI_SCK_PIN, GPIO_FUNC_SPI);
    gpio_set_function(OHBP_SPI_TX_PIN, GPIO_FUNC_SPI);
    gpio_init(OHBP_SPI_CS0_PIN);
    gpio_init(OHBP_SPI_CS1_PIN);
    gpio_pull_up(OHBP_SPI_CS0_PIN);
    gpio_pull_up(OHBP_SPI_CS1_PIN);
    gpio_put(OHBP_SPI_CS0_PIN, 1);
    gpio_put(OHBP_SPI_CS1_PIN, 1);
    gpio_set_dir(OHBP_SPI_CS0_PIN, GPIO_OUT);
    gpio_set_dir(OHBP_SPI_CS1_PIN, GPIO_OUT);
    spi_set_format(spi0, 8, SPI_CPOL_0, SPI_CPHA_0, SPI_MSB_FIRST);
}

uint32_t ohbp_board_spi_set_baudrate(uint32_t clock_hz)
{
    return spi_set_baudrate(spi0, clock_hz);
}

void ohbp_board_init(void)
{
    ohbp_board_i2c_init(100000u);
    ohbp_board_spi_init(100000u);
}
