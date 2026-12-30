// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#ifndef OHBP_CHANNEL_TASKS_H
#define OHBP_CHANNEL_TASKS_H

#include <stdbool.h>
#include <stdint.h>

typedef enum {
    OHBP_CHANNEL_I2C,
    OHBP_CHANNEL_SPI,
    OHBP_CHANNEL_COUNT,
} ohbp_channel_id_t;

/*
 * Channel tasks own bus execution. The USB-owner task is the only caller of
 * the functions below; none of them waits for bus work.
 */

/* Reserve channel storage and create every channel task. Returns false if any
 * channel cannot be advertised. */
bool ohbp_channels_start(void);
/* Install a new session generation with the given published ID. */
void ohbp_channels_session_start(uint16_t session_id);
uint16_t ohbp_channels_session_id(void);
/* Deliver one well-sized data report and hand a complete request to its task. */
void ohbp_channels_receive(ohbp_channel_id_t channel, const uint8_t report[64]);
/* Count a wrong-size report with this channel's data report ID. */
void ohbp_channels_count_discard(ohbp_channel_id_t channel);
/* Build the next ready Input frame; it stays current until committed. */
bool ohbp_channels_next_frame(ohbp_channel_id_t channel, uint8_t frame[64]);
void ohbp_channels_commit_frame(ohbp_channel_id_t channel);
/* Apply an adapter-side transport failure to one channel until session end. */
void ohbp_channels_restrict(ohbp_channel_id_t channel);
/* Fill a 63-byte INFO payload from one coherent snapshot. */
void ohbp_channels_build_info(ohbp_channel_id_t channel, uint8_t report[63]);
/* Close execution entry for an accepted System Reset. */
void ohbp_channels_close_for_reboot(void);
bool ohbp_channels_idle(void);
void ohbp_channels_suspend(void);
void ohbp_channels_resume(void);

#endif
