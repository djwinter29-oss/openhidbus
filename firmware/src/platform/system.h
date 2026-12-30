// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#ifndef OHBP_PLATFORM_SYSTEM_H
#define OHBP_PLATFORM_SYSTEM_H

#include <stdint.h>

/* Monotonic microseconds since boot. */
uint64_t ohbp_system_time_us(void);
/* Word kept by the candidate restart-surviving session-ID store. */
uint32_t ohbp_system_session_store_read(void);
void ohbp_system_session_store_write(uint32_t value);
uint32_t ohbp_system_random32(void);
/* Arm a watchdog restart after the given delay; a later call replaces it. */
void ohbp_system_restart_after_ms(uint32_t delay_ms);
/* Halt on an unrecoverable startup or integration failure. */
_Noreturn void ohbp_system_fatal(const char *reason);

#endif
