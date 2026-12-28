// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#ifndef OPENHIDBUS_HID_OUTPUT_H
#define OPENHIDBUS_HID_OUTPUT_H

#include <stdbool.h>
#include <stdint.h>

bool decode_hid_output(uint8_t report_id, const uint8_t *buffer, uint16_t length,
                       uint8_t report[64]);

#endif
