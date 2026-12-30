// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "i2c_transfer.h"

enum {
    STATUS_OK = 0x00,
    STATUS_ADDRESS_NACK = 0x10,
    STATUS_DATA_NACK = 0x11,
    STATUS_ARBITRATION_LOST = 0x12,
    STATUS_BUS_ERROR = 0x14,
    STATUS_INTERNAL = 0x15,
};

#define COUNT_UNKNOWN 0xffffu

// Maps a failed message to its status and confirmed progress. Only a
// released bus permits a status other than INTERNAL.
static uint8_t failure_status(const ohbp_i2c_message_t *message,
                              uint16_t requested, uint16_t *count)
{
    bool known = message->count < requested;
    *count = known ? message->count : COUNT_UNKNOWN;
    if (!message->released || message->abort == OHBP_I2C_ABORT_TIMEOUT) {
        return STATUS_INTERNAL;
    }
    switch (message->abort) {
    case OHBP_I2C_ABORT_ADDRESS_NACK:
        *count = 0;
        return STATUS_ADDRESS_NACK;
    case OHBP_I2C_ABORT_DATA_NACK:
        return STATUS_DATA_NACK;
    case OHBP_I2C_ABORT_ARBITRATION_LOST:
        return STATUS_ARBITRATION_LOST;
    default:
        return STATUS_BUS_ERROR;
    }
}

static bool failed(const ohbp_i2c_message_t *message, uint16_t requested)
{
    // A successful write without STOP keeps the bus for the repeated START.
    return message->abort != OHBP_I2C_ABORT_NONE || message->count != requested;
}

ohbp_i2c_transfer_result_t ohbp_i2c_transfer(
    const ohbp_i2c_transfer_io_t *io, uint8_t target,
    const uint8_t *write_data, uint16_t write_count,
    uint8_t *read_data, uint16_t read_count)
{
    ohbp_i2c_transfer_result_t result = {STATUS_OK, 0, 0};

    if (write_count) {
        ohbp_i2c_message_t written = io->write(io->context, target, write_data,
                                               write_count, read_count != 0);
        if (failed(&written, write_count)) {
            result.status = failure_status(&written, write_count,
                                           &result.write_count);
            return result;
        }
        result.write_count = write_count;
    }

    if (read_count) {
        ohbp_i2c_message_t received =
            io->read(io->context, target, read_data, read_count, false);
        if (failed(&received, read_count)) {
            uint16_t count;
            result.status = failure_status(&received, read_count, &count);
            // Bytes after an unknown point are unreliable, so none are returned.
            result.read_count = count == COUNT_UNKNOWN ? 0 : count;
        } else {
            result.read_count = read_count;
        }
    }
    return result;
}
