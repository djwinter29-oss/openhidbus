// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "platform/spi_bus.h"

#include "config/board_pins.h"
#include "config/capabilities.h"
#include "drivers/spi/spi_clock.h"
#include "hardware/clocks.h"
#include "hardware/gpio.h"
#include "hardware/spi.h"
#include "pico/stdlib.h"

static const uint8_t select_pins[] = {OHBP_SPI_CS0_PIN, OHBP_SPI_CS1_PIN};

_Static_assert(sizeof(select_pins) == OHBP_SPI_CS_COUNT,
               "Each advertised SPI chip select needs a board pin");

static ohbp_spi_clock_t select_clock(uint32_t ceiling_hz)
{
    ohbp_spi_clock_t clock;
    if (!ohbp_spi_select_clock(clock_get_hz(clk_peri), ceiling_hz, &clock)) {
        panic("Cannot select SPI clock");
    }
    return clock;
}

void ohbp_spi_bus_init(uint32_t clock_hz)
{
    spi_init(spi0, clock_hz);
    if (ohbp_spi_bus_set_clock(clock_hz) != clock_hz) {
        panic("Cannot restore SPI clock");
    }
    gpio_set_function(OHBP_SPI_RX_PIN, GPIO_FUNC_SPI);
    gpio_set_function(OHBP_SPI_SCK_PIN, GPIO_FUNC_SPI);
    gpio_set_function(OHBP_SPI_TX_PIN, GPIO_FUNC_SPI);
    for (unsigned i = 0; i < OHBP_SPI_CS_COUNT; ++i) {
        gpio_init(select_pins[i]);
        gpio_pull_up(select_pins[i]);
        gpio_put(select_pins[i], 1);
        gpio_set_dir(select_pins[i], GPIO_OUT);
    }
    spi_set_format(spi0, 8, SPI_CPOL_0, SPI_CPHA_0, SPI_MSB_FIRST);
}

uint32_t ohbp_spi_bus_set_clock(uint32_t clock_hz)
{
    ohbp_spi_clock_t clock = select_clock(clock_hz);
    spi_hw_t *hw = spi_get_hw(spi0);
    uint32_t enabled = hw->cr1 & SPI_SSPCR1_SSE_BITS;
    hw_clear_bits(&hw->cr1, SPI_SSPCR1_SSE_BITS);
    hw->cpsr = clock.prescale;
    hw_write_masked(&hw->cr0, (uint32_t)(clock.postdiv - 1u) << SPI_SSPCR0_SCR_LSB,
                    SPI_SSPCR0_SCR_BITS);
    hw_set_bits(&hw->cr1, enabled);
    return clock.hz;
}

uint32_t ohbp_spi_bus_selected_clock(uint32_t ceiling_hz)
{
    return select_clock(ceiling_hz).hz;
}

int ohbp_spi_bus_exchange(uint8_t select, uint8_t mode, const uint8_t *tx,
                          uint8_t *rx, uint16_t count)
{
    uint8_t pin = select_pins[select];
    spi_set_format(spi0, 8, (spi_cpol_t)(mode >> 1), (spi_cpha_t)(mode & 1u),
                   SPI_MSB_FIRST);
    gpio_put(pin, 0);
    int transferred = spi_write_read_blocking(spi0, tx, rx, count);
    gpio_put(pin, 1);
    return transferred;
}
