// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#ifndef OHBP_PLATFORM_I2C_BUS_H
#define OHBP_PLATFORM_I2C_BUS_H

#include <stdint.h>

#include "drivers/i2c/i2c_probe.h"
#include "drivers/i2c/i2c_transfer.h"

/* Board binding for the I2C channel controller and pins. */

/* Initialize, or reinitialize after a channel reset, the controller and pins. */
void ohbp_i2c_bus_init(uint32_t clock_hz);
/* Program the controller clock; returns the SDK-reported rate. */
uint32_t ohbp_i2c_bus_set_clock(uint32_t clock_hz);
/* Controller source clock used for exact-rate validation. */
uint32_t ohbp_i2c_bus_source_hz(void);
/* Address-only write probe driven by GPIO, bounded by cutoff_us. Returns
 * RESOURCE_BUSY without bus activity if the controller is still active. */
i2c_probe_result_t ohbp_i2c_bus_write_probe(uint8_t target, uint64_t cutoff_us,
                                            uint32_t clock_hz);
/* Seven-bit write, read or combined write-read transfer ending by cutoff_us. */
ohbp_i2c_transfer_result_t ohbp_i2c_bus_transfer(
    uint8_t target, const uint8_t *write_data, uint16_t write_count,
    uint8_t *read_data, uint16_t read_count, uint64_t cutoff_us);

#endif
