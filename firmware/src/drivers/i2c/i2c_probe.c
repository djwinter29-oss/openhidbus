// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "i2c_probe.h"

enum {
    PROBE_OK = 0x00,
    PROBE_BUS_BUSY = 0x07,
    PROBE_ADDRESS_NACK = 0x10,
    PROBE_ARBITRATION_LOST = 0x12,
    PROBE_BUS_TIMEOUT = 0x13,
    PROBE_BUS_ERROR = 0x14,
};

static bool wait_scl_high(const i2c_probe_io_t *io)
{
    while (!io->scl_high(io->context)) {
        if (io->expired(io->context)) return false;
    }
    return !io->expired(io->context);
}

static bool wait_half_period(const i2c_probe_io_t *io)
{
    io->half_period(io->context);
    return !io->expired(io->context);
}

static uint8_t pull_scl_low(const i2c_probe_io_t *io)
{
    io->scl_low(io->context, true);
    if (!wait_half_period(io)) return PROBE_BUS_TIMEOUT;
    return io->scl_high(io->context) ? PROBE_BUS_ERROR : PROBE_OK;
}

static void release_lines(const i2c_probe_io_t *io)
{
    io->sda_low(io->context, false);
    io->scl_low(io->context, false);
}

static void attempt_cleanup_stop(const i2c_probe_io_t *io)
{
    if (io->cleanup_expired(io->context)) return;
    io->scl_low(io->context, true);
    io->half_period(io->context);
    if (io->cleanup_expired(io->context) || io->scl_high(io->context)) return;
    io->sda_low(io->context, true);
    io->half_period(io->context);
    if (io->cleanup_expired(io->context)) return;
    io->scl_low(io->context, false);
    while (!io->scl_high(io->context)) {
        if (io->cleanup_expired(io->context)) return;
    }
    io->half_period(io->context);
    if (io->cleanup_expired(io->context)) return;
    io->sda_low(io->context, false);
}

i2c_probe_result_t i2c_probe_write(const i2c_probe_io_t *io, uint8_t address)
{
    i2c_probe_result_t result = {PROBE_OK, false};
    bool stop_completed = false;
    release_lines(io);
    for (;;) {
        while (!io->sda_high(io->context) || !io->scl_high(io->context)) {
            if (io->expired(io->context)) {
                result.status = PROBE_BUS_BUSY;
                return result;
            }
        }
        if (!wait_half_period(io)) {
            result.status = PROBE_BUS_BUSY;
            return result;
        }
        if (io->sda_high(io->context) && io->scl_high(io->context)) break;
    }
    if (io->expired(io->context)) {
        result.status = PROBE_BUS_BUSY;
        return result;
    }
    io->sda_low(io->context, true);
    result.started = true;
    if (!wait_half_period(io)) {
        result.status = PROBE_BUS_TIMEOUT;
        goto out;
    }
    if (io->sda_high(io->context)) {
        result.status = PROBE_BUS_ERROR;
        result.started = false;
        goto out;
    }
    result.status = pull_scl_low(io);
    if (result.status != PROBE_OK) goto out;

    uint8_t address_byte = (uint8_t)(address << 1);
    for (uint8_t mask = 0x80; mask != 0; mask >>= 1) {
        bool high = (address_byte & mask) != 0;
        io->sda_low(io->context, !high);
        if (!wait_half_period(io)) {
            result.status = PROBE_BUS_TIMEOUT;
            goto out;
        }
        if (!high && io->sda_high(io->context)) {
            result.status = PROBE_BUS_ERROR;
            goto out;
        }
        io->scl_low(io->context, false);
        if (!wait_scl_high(io) || !wait_half_period(io)) {
            result.status = high && io->scl_high(io->context) &&
                                    !io->sda_high(io->context)
                                ? PROBE_ARBITRATION_LOST
                                : PROBE_BUS_TIMEOUT;
            goto out;
        }
        if (high && !io->sda_high(io->context)) {
            result.status = PROBE_ARBITRATION_LOST;
            goto out;
        }
        result.status = pull_scl_low(io);
        if (result.status != PROBE_OK) goto out;
    }

    io->sda_low(io->context, false);
    if (!wait_half_period(io)) {
        result.status = PROBE_BUS_TIMEOUT;
        goto out;
    }
    io->scl_low(io->context, false);
    if (!wait_scl_high(io) || !wait_half_period(io)) {
        result.status = PROBE_BUS_TIMEOUT;
        goto out;
    }
    if (io->sda_high(io->context)) result.status = PROBE_ADDRESS_NACK;
    uint8_t stop_clock_status = pull_scl_low(io);
    if (stop_clock_status != PROBE_OK) {
        if (result.status == PROBE_OK) result.status = stop_clock_status;
        goto out;
    }
    io->sda_low(io->context, true);
    if (!wait_half_period(io)) {
        if (result.status == PROBE_OK) result.status = PROBE_BUS_TIMEOUT;
        goto out;
    }
    io->scl_low(io->context, false);
    if (!wait_scl_high(io) || !wait_half_period(io)) {
        if (result.status == PROBE_OK) result.status = PROBE_BUS_TIMEOUT;
        goto out;
    }
    io->sda_low(io->context, false);
    stop_completed = true;
    if (!wait_half_period(io)) {
        if (result.status == PROBE_OK) result.status = PROBE_BUS_TIMEOUT;
        goto out;
    }
    if ((!io->sda_high(io->context) || !io->scl_high(io->context)) &&
        result.status == PROBE_OK) {
        result.status = PROBE_BUS_ERROR;
    }
out:
    if (result.started && !stop_completed &&
        result.status != PROBE_ARBITRATION_LOST) {
        attempt_cleanup_stop(io);
    }
    release_lines(io);
    return result;
}
