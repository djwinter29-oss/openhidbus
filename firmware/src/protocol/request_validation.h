// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#ifndef OHBP_REQUEST_VALIDATION_H
#define OHBP_REQUEST_VALIDATION_H

#include <stdbool.h>
#include <stdint.h>

bool ohbp_should_start_reboot(bool rebooting, const uint8_t *report, uint16_t length);
uint8_t ohbp_i2c_clock_rate_is_exact(uint32_t requested_hz,
                                    uint32_t source_hz);
uint8_t ohbp_i2c_clock_failure_status(uint32_t committed_hz,
                                     uint32_t restored_hz, uint8_t *state,
                                     uint16_t *faults);
uint8_t ohbp_validate_i2c_request(const uint8_t *request, uint16_t length,
                                  uint8_t state, uint8_t clock_set,
                                  uint32_t source_hz, bool reset_safe);
uint8_t ohbp_validate_spi_request(const uint8_t *request, uint16_t length,
                                  uint8_t state, uint8_t clock_set,
                                  bool reset_safe);

#endif
