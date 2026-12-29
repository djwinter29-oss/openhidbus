// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#ifndef OHBP_I2C_TRANSFER_H
#define OHBP_I2C_TRANSFER_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    void *context;
    int (*write)(void *context, uint8_t target, const uint8_t *data,
                 uint16_t count, bool no_stop);
    int (*read)(void *context, uint8_t target, uint8_t *data,
                uint16_t count, bool no_stop);
} ohbp_i2c_transfer_io_t;

typedef struct {
    uint8_t status;
    uint16_t write_count;
    uint16_t read_count;
} ohbp_i2c_transfer_result_t;

ohbp_i2c_transfer_result_t ohbp_i2c_transfer(
    const ohbp_i2c_transfer_io_t *io, uint8_t target,
    const uint8_t *write_data, uint16_t write_count,
    uint8_t *read_data, uint16_t read_count);

#endif
