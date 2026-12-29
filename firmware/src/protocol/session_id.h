// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#ifndef OHBP_SESSION_ID_H
#define OHBP_SESSION_ID_H

#include <stdint.h>

/*
 * Session IDs are kept in a store that may survive an MCU restart. The stored
 * word carries a marker so cleared or unrelated contents are not trusted.
 */
#define OHBP_SESSION_ID_MARKER 0x0b1d0000u

/* Return the next nonzero session ID. A valid stored ID is advanced so
 * consecutive IDs differ; otherwise the nonzero form of the seed is used. */
uint16_t ohbp_session_id_next(uint32_t stored, uint32_t seed);
uint32_t ohbp_session_id_store_value(uint16_t session_id);

#endif
