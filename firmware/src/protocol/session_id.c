// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "session_id.h"

uint16_t ohbp_session_id_next(uint32_t stored, uint32_t seed)
{
    uint16_t previous = (uint16_t)stored;
    if ((stored & 0xffff0000u) == OHBP_SESSION_ID_MARKER && previous != 0) {
        uint16_t next = (uint16_t)(previous + 1u);
        return next == 0 ? 1u : next;
    }
    uint16_t candidate = (uint16_t)(seed ^ (seed >> 16));
    return candidate == 0 ? 1u : candidate;
}

uint32_t ohbp_session_id_store_value(uint16_t session_id)
{
    return OHBP_SESSION_ID_MARKER | session_id;
}
