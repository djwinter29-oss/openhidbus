// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "platform/i2c_bus.h"

#include "config/board_pins.h"
#include "hardware/clocks.h"
#include "hardware/gpio.h"
#include "hardware/i2c.h"
#include "pico/stdlib.h"
#include "protocol/ohbp_wire.h"

// Time after the cutoff allowed for an aborted transaction to release the bus.
#define OHBP_I2C_CLEANUP_US 3000u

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
    return time_us_64() >= probe->cutoff + OHBP_I2C_CLEANUP_US;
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
    // Observed on hardware: after a probe the controller left the next queued
    // command unstarted. Resetting it before it drives the pins again avoids
    // that state.
    i2c_init(i2c0, clock_hz);
    gpio_set_function(OHBP_I2C_SDA_PIN, GPIO_FUNC_I2C);
    gpio_set_function(OHBP_I2C_SCL_PIN, GPIO_FUNC_I2C);
    return result;
}

// The SDK blocking calls clear the abort reason before returning, so they
// cannot tell an address NACK from other aborts. These follow the same
// controller sequence but keep the reason and confirm the bus is released.
static bool restart_next;

static bool expired(uint64_t cutoff_us)
{
    return time_us_64() >= cutoff_us;
}

static bool aborted(const i2c_hw_t *hw)
{
    return hw->raw_intr_stat & I2C_IC_RAW_INTR_STAT_TX_ABRT_BITS;
}

static void begin_message(i2c_hw_t *hw, uint8_t target)
{
    if (restart_next) return;
    hw->enable = 0;
    hw->tar = target;
    hw->enable = 1;
    (void)hw->clr_tx_abrt;
    (void)hw->clr_stop_det;
}

static bool wait_released(const i2c_hw_t *hw, uint64_t cutoff_us)
{
    while (hw->status & I2C_IC_STATUS_MST_ACTIVITY_BITS) {
        if (expired(cutoff_us + OHBP_I2C_CLEANUP_US)) return false;
        tight_loop_contents();
    }
    return true;
}

static ohbp_i2c_message_t end_message(i2c_hw_t *hw, ohbp_i2c_abort_t abort,
                                      uint16_t count, uint64_t cutoff_us)
{
    restart_next = false;
    // The controller sends STOP itself after an abort, or releases the bus
    // after losing arbitration.
    bool released = wait_released(hw, cutoff_us);
    (void)hw->clr_stop_det;
    return (ohbp_i2c_message_t){abort, count, released};
}

static ohbp_i2c_message_t abort_message(i2c_hw_t *hw, uint16_t count,
                                        uint64_t cutoff_us)
{
    uint32_t source = hw->tx_abrt_source;
    (void)hw->clr_tx_abrt;
    ohbp_i2c_abort_t abort = OHBP_I2C_ABORT_OTHER;
    if (source & I2C_IC_TX_ABRT_SOURCE_ARB_LOST_BITS) {
        abort = OHBP_I2C_ABORT_ARBITRATION_LOST;
    } else if (source & I2C_IC_TX_ABRT_SOURCE_ABRT_7B_ADDR_NOACK_BITS) {
        abort = OHBP_I2C_ABORT_ADDRESS_NACK;
    } else if (source & I2C_IC_TX_ABRT_SOURCE_ABRT_TXDATA_NOACK_BITS) {
        abort = OHBP_I2C_ABORT_DATA_NACK;
    }
    return end_message(hw, abort, count, cutoff_us);
}

// Completes a message that ends with STOP, or keeps the bus for a restart.
// `late_count` is the progress to report if the abort arrives only now.
static ohbp_i2c_message_t complete_message(i2c_hw_t *hw, uint16_t count,
                                           uint16_t late_count, bool no_stop,
                                           uint64_t cutoff_us)
{
    if (no_stop) {
        restart_next = true;
        return (ohbp_i2c_message_t){OHBP_I2C_ABORT_NONE, count, false};
    }
    while (!(hw->raw_intr_stat & I2C_IC_RAW_INTR_STAT_STOP_DET_BITS)) {
        if (aborted(hw)) return abort_message(hw, late_count, cutoff_us);
        if (expired(cutoff_us)) {
            return end_message(hw, OHBP_I2C_ABORT_TIMEOUT, count, cutoff_us);
        }
        tight_loop_contents();
    }
    if (aborted(hw)) return abort_message(hw, late_count, cutoff_us);
    (void)hw->clr_stop_det;
    restart_next = false;
    return (ohbp_i2c_message_t){OHBP_I2C_ABORT_NONE, count, true};
}

static ohbp_i2c_message_t bus_write(void *context, uint8_t target,
                                    const uint8_t *data, uint16_t count,
                                    bool no_stop)
{
    const uint64_t cutoff_us = *(const uint64_t *)context;
    i2c_hw_t *hw = i2c_get_hw(i2c0);
    bool restart = restart_next;
    begin_message(hw, target);
    for (uint16_t i = 0; i < count; ++i) {
        bool last = i + 1u == count;
        hw->data_cmd = bool_to_bit(i == 0 && restart) << I2C_IC_DATA_CMD_RESTART_LSB |
                       bool_to_bit(last && !no_stop) << I2C_IC_DATA_CMD_STOP_LSB |
                       data[i];
        // With TX_EMPTY_CTRL (set by i2c_init), TX_EMPTY waits until byte i
        // has left the shift register; as in the SDK, an abort seen here
        // means bytes before i were acknowledged.
        while (!(hw->raw_intr_stat & I2C_IC_RAW_INTR_STAT_TX_EMPTY_BITS) &&
               !aborted(hw)) {
            if (expired(cutoff_us)) {
                return end_message(hw, OHBP_I2C_ABORT_TIMEOUT, i, cutoff_us);
            }
            tight_loop_contents();
        }
        if (aborted(hw)) return abort_message(hw, i, cutoff_us);
    }
    return complete_message(hw, count, (uint16_t)(count - 1u), no_stop, cutoff_us);
}

static ohbp_i2c_message_t bus_read(void *context, uint8_t target, uint8_t *data,
                                   uint16_t count, bool no_stop)
{
    const uint64_t cutoff_us = *(const uint64_t *)context;
    i2c_hw_t *hw = i2c_get_hw(i2c0);
    bool restart = restart_next;
    begin_message(hw, target);
    for (uint16_t i = 0; i < count; ++i) {
        bool last = i + 1u == count;
        while (!i2c_get_write_available(i2c0)) {
            if (expired(cutoff_us)) {
                return end_message(hw, OHBP_I2C_ABORT_TIMEOUT, i, cutoff_us);
            }
            tight_loop_contents();
        }
        hw->data_cmd = bool_to_bit(i == 0 && restart) << I2C_IC_DATA_CMD_RESTART_LSB |
                       bool_to_bit(last && !no_stop) << I2C_IC_DATA_CMD_STOP_LSB |
                       I2C_IC_DATA_CMD_CMD_BITS;
        while (!i2c_get_read_available(i2c0)) {
            if (aborted(hw)) return abort_message(hw, i, cutoff_us);
            if (expired(cutoff_us)) {
                return end_message(hw, OHBP_I2C_ABORT_TIMEOUT, i, cutoff_us);
            }
            tight_loop_contents();
        }
        data[i] = (uint8_t)hw->data_cmd;
    }
    return complete_message(hw, count, count, no_stop, cutoff_us);
}

ohbp_i2c_transfer_result_t ohbp_i2c_bus_transfer(
    uint8_t target, const uint8_t *write_data, uint16_t write_count,
    uint8_t *read_data, uint16_t read_count, uint64_t cutoff_us)
{
    const ohbp_i2c_transfer_io_t io = {&cutoff_us, bus_write, bus_read};
    return ohbp_i2c_transfer(&io, target, write_data, write_count, read_data,
                             read_count);
}
