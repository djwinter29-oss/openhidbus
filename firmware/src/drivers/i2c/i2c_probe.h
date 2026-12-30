// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#ifndef OPENHIDBUS_I2C_PROBE_H
#define OPENHIDBUS_I2C_PROBE_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    void *context;
    void (*sda_low)(void *context, bool low);
    void (*scl_low)(void *context, bool low);
    bool (*sda_high)(void *context);
    bool (*scl_high)(void *context);
    bool (*expired)(void *context);
    bool (*cleanup_expired)(void *context);
    void (*half_period)(void *context);
} i2c_probe_io_t;

typedef struct {
    uint8_t status;
    bool started;
} i2c_probe_result_t;

i2c_probe_result_t i2c_probe_write(const i2c_probe_io_t *io, uint8_t address);

#endif
