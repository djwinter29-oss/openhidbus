// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "platform/i2c_bus.h"

#include "config/board_pins.h"
#include "hardware/clocks.h"
#include "hardware/gpio.h"
#include "hardware/i2c.h"
#include "pico/stdlib.h"
#include "protocol/ohbp_wire.h"

#define OHBP_I2C_PROBE_CLEANUP_US 3000u

typedef struct {
    uint64_t cutoff;
    uint32_t half_cycles;
} probe_context_t;

void ohbp_i2c_bus_init(uint32_t clock_hz)
{
    i2c_init(i2c0, clock_hz);
    gpio_set_function(OHBP_I2C_SDA_PIN, GPIO_FUNC_I2C);
    gpio_set_function(OHBP_I2C_SCL_PIN, GPIO_FUNC_I2C);
    gpio_pull_up(OHBP_I2C_SDA_PIN);
    gpio_pull_up(OHBP_I2C_SCL_PIN);
}

uint32_t ohbp_i2c_bus_set_clock(uint32_t clock_hz)
{
    return i2c_set_baudrate(i2c0, clock_hz);
}

uint32_t ohbp_i2c_bus_source_hz(void)
{
    return clock_get_hz(clk_sys);
}

static void probe_sda_low(void *context, bool low)
{
    (void)context;
    gpio_set_dir(OHBP_I2C_SDA_PIN, low);
}

static void probe_scl_low(void *context, bool low)
{
    (void)context;
    gpio_set_dir(OHBP_I2C_SCL_PIN, low);
}

static bool probe_sda_high(void *context)
{
    (void)context;
    return gpio_get(OHBP_I2C_SDA_PIN);
}

static bool probe_scl_high(void *context)
{
    (void)context;
    return gpio_get(OHBP_I2C_SCL_PIN);
}

static bool probe_expired(void *context)
{
    const probe_context_t *probe = context;
    return time_us_64() >= probe->cutoff;
}

static bool probe_cleanup_expired(void *context)
{
    const probe_context_t *probe = context;
    return time_us_64() >= probe->cutoff + OHBP_I2C_PROBE_CLEANUP_US;
}

static void probe_half_period(void *context)
{
    const probe_context_t *probe = context;
    busy_wait_at_least_cycles(probe->half_cycles);
}

i2c_probe_result_t ohbp_i2c_bus_write_probe(uint8_t target, uint64_t cutoff_us,
                                            uint32_t clock_hz)
{
    while (i2c_get_hw(i2c0)->status & I2C_IC_STATUS_ACTIVITY_BITS) {
        if (time_us_64() >= cutoff_us) {
            return (i2c_probe_result_t){OHBP_STATUS_RESOURCE_BUSY, false};
        }
        tight_loop_contents();
    }
    probe_context_t context = {
        cutoff_us,
        (clock_get_hz(clk_sys) + 2u * clock_hz - 1u) / (2u * clock_hz),
    };
    const i2c_probe_io_t io = {
        &context, probe_sda_low, probe_scl_low, probe_sda_high,
        probe_scl_high, probe_expired, probe_cleanup_expired, probe_half_period,
    };

    gpio_put(OHBP_I2C_SDA_PIN, 0);
    gpio_put(OHBP_I2C_SCL_PIN, 0);
    gpio_set_dir(OHBP_I2C_SDA_PIN, GPIO_IN);
    gpio_set_dir(OHBP_I2C_SCL_PIN, GPIO_IN);
    gpio_set_function(OHBP_I2C_SDA_PIN, GPIO_FUNC_SIO);
    gpio_set_function(OHBP_I2C_SCL_PIN, GPIO_FUNC_SIO);
    i2c_probe_result_t result = i2c_probe_write(&io, target);
    gpio_set_function(OHBP_I2C_SDA_PIN, GPIO_FUNC_I2C);
    gpio_set_function(OHBP_I2C_SCL_PIN, GPIO_FUNC_I2C);
    return result;
}

static int sdk_i2c_write(void *context, uint8_t target, const uint8_t *data,
                         uint16_t count, bool no_stop)
{
    const uint64_t *cutoff = context;
    return i2c_write_blocking_until(i2c0, target, data, count, no_stop,
                                    from_us_since_boot(*cutoff));
}

static int sdk_i2c_read(void *context, uint8_t target, uint8_t *data,
                        uint16_t count, bool no_stop)
{
    const uint64_t *cutoff = context;
    return i2c_read_blocking_until(i2c0, target, data, count, no_stop,
                                   from_us_since_boot(*cutoff));
}

ohbp_i2c_transfer_result_t ohbp_i2c_bus_transfer(
    uint8_t target, const uint8_t *write_data, uint16_t write_count,
    uint8_t *read_data, uint16_t read_count, uint64_t cutoff_us)
{
    const ohbp_i2c_transfer_io_t io = {&cutoff_us, sdk_i2c_write, sdk_i2c_read};
    return ohbp_i2c_transfer(&io, target, write_data, write_count, read_data,
                             read_count);
}
