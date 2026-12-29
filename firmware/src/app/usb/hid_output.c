// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "hid_output.h"

#include <string.h>

bool decode_hid_output(uint8_t report_id, const uint8_t *buffer, uint16_t length,
                       uint8_t report[64])
{
    if (report_id == 0) {
        if (length != 64) return false;
        memcpy(report, buffer, 64);
    } else {
        if (length != 63) return false;
        report[0] = report_id;
        memcpy(&report[1], buffer, 63);
    }
    return true;
}
