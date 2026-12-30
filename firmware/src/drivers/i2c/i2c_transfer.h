// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#ifndef OHBP_I2C_TRANSFER_H
#define OHBP_I2C_TRANSFER_H

#include <stdbool.h>
#include <stdint.h>

typedef enum {
    OHBP_I2C_ABORT_NONE,
    OHBP_I2C_ABORT_ADDRESS_NACK,
    OHBP_I2C_ABORT_DATA_NACK,
    OHBP_I2C_ABORT_ARBITRATION_LOST,
    OHBP_I2C_ABORT_OTHER,
    OHBP_I2C_ABORT_TIMEOUT,
} ohbp_i2c_abort_t;

// Outcome of one I2C message. `count` is the number of bytes acknowledged
// (write) or received (read) before any abort. `released` is true once the
// controller has stopped and no longer drives SDA or SCL.
typedef struct {
    ohbp_i2c_abort_t abort;
    uint16_t count;
    bool released;
} ohbp_i2c_message_t;

typedef struct {
    void *context;
    ohbp_i2c_message_t (*write)(void *context, uint8_t target,
                                const uint8_t *data, uint16_t count,
                                bool no_stop);
    ohbp_i2c_message_t (*read)(void *context, uint8_t target, uint8_t *data,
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
