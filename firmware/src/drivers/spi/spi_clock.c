// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "spi_clock.h"

bool ohbp_spi_select_clock(uint32_t source_hz, uint32_t ceiling_hz,
                           ohbp_spi_clock_t *clock)
{
    if (source_hz == 0 || ceiling_hz == 0) return false;

    uint32_t minimum_divisor =
        (uint32_t)((uint64_t)source_hz / ((uint64_t)ceiling_hz + 1u)) + 1u;
    uint32_t best_divisor = 0;
    uint16_t best_prescale = 0;
    uint16_t best_postdiv = 0;
    for (uint16_t prescale = 2; prescale <= 254; prescale += 2) {
        uint32_t postdiv = (minimum_divisor + prescale - 1u) / prescale;
        if (postdiv > 256u) continue;
        uint32_t divisor = prescale * postdiv;
        if (best_divisor == 0 || divisor < best_divisor) {
            best_divisor = divisor;
            best_prescale = prescale;
            best_postdiv = (uint16_t)postdiv;
        }
    }
    if (best_divisor == 0 || best_divisor > source_hz) return false;
    clock->hz = source_hz / best_divisor;
    clock->prescale = best_prescale;
    clock->postdiv = best_postdiv;
    return true;
}
