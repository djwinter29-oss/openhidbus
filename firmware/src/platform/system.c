// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "platform/system.h"

#include "hardware/watchdog.h"
#include "pico/platform/panic.h"
#include "pico/rand.h"
#include "pico/time.h"

/* Watchdog scratch register 0 is the candidate session-ID store; the Pico SDK
 * reserves registers 4 to 7 for its own reboot handling. */
#define OHBP_SESSION_ID_SCRATCH 0u

uint64_t ohbp_system_time_us(void)
{
    return time_us_64();
}

uint32_t ohbp_system_session_store_read(void)
{
    return watchdog_hw->scratch[OHBP_SESSION_ID_SCRATCH];
}

void ohbp_system_session_store_write(uint32_t value)
{
    watchdog_hw->scratch[OHBP_SESSION_ID_SCRATCH] = value;
}

uint32_t ohbp_system_random32(void)
{
    return get_rand_32();
}

void ohbp_system_restart_after_ms(uint32_t delay_ms)
{
    watchdog_reboot(0, 0, delay_ms);
}

void ohbp_system_fatal(const char *reason)
{
    panic("%s", reason);
}
