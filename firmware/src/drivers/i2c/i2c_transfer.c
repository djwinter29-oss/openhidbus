// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "i2c_transfer.h"

ohbp_i2c_transfer_result_t ohbp_i2c_transfer(
    const ohbp_i2c_transfer_io_t *io, uint8_t target,
    const uint8_t *write_data, uint16_t write_count,
    uint8_t *read_data, uint16_t read_count)
{
    ohbp_i2c_transfer_result_t result = {0, 0, 0};

    if (write_count) {
        int written = io->write(io->context, target, write_data, write_count,
                                read_count != 0);
        if (written != write_count) {
            // The SDK exposes confirmed data-NACK progress only on a short write.
            result.write_count = written >= 0 && written < write_count
                                     ? (uint16_t)written
                                     : 0xffffu;
            result.status = 0x15;
            return result;
        }
        result.write_count = write_count;
    }

    if (read_count) {
        int received = io->read(io->context, target, read_data, read_count, false);
        if (received >= 0 && received <= read_count) {
            result.read_count = (uint16_t)received;
        }
        if (received != read_count) {
            result.status = 0x15;
        }
    }
    return result;
}
