// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#ifndef OHBP_CHANNEL_BUFFER_H
#define OHBP_CHANNEL_BUFFER_H

#include <stdbool.h>
#include <stdint.h>

#define OHBP_MAX_MESSAGE 256u
#define OHBP_REPORT_SIZE 64u
#define OHBP_FRAME_DATA_SIZE 60u

typedef enum {
    OHBP_FRAME_PARTIAL,
    OHBP_FRAME_COMPLETE,
    OHBP_FRAME_INVALID,
    OHBP_FRAME_INVALID_WITH_PARTIAL,
    OHBP_FRAME_DROPPED_REQUEST,
    OHBP_FRAME_BUSY,
} ohbp_frame_result_t;

/* The USB-owner task exclusively owns this state; it is not thread-safe. */
typedef struct {
    uint8_t request[OHBP_MAX_MESSAGE];
    uint16_t request_length;
    uint8_t expected_index;
    bool receiving;
    bool busy;
    bool request_ready;
    uint8_t response[OHBP_MAX_MESSAGE];
    uint16_t response_length;
    uint16_t response_sent;
    uint16_t last_sequence;
    uint16_t pending_sequence;
    bool has_last_sequence;
} ohbp_channel_buffer_t;

void ohbp_channel_buffer_reset(ohbp_channel_buffer_t *channel);
ohbp_frame_result_t ohbp_channel_buffer_receive(ohbp_channel_buffer_t *channel,
                                                const uint8_t report[OHBP_REPORT_SIZE]);
void ohbp_channel_buffer_dispatch(
    ohbp_channel_buffer_t *channel, bool enabled,
    void (*dispatch)(void *context, const uint8_t *request, uint16_t length,
                     bool duplicate),
    void *context);
bool ohbp_channel_buffer_response_frame(const ohbp_channel_buffer_t *channel,
                                        uint8_t report_id,
                                        uint8_t report[OHBP_REPORT_SIZE]);
/* Commit the current response frame only after backend acceptance.
 * Returns true when that frame is the final one. */
bool ohbp_channel_buffer_commit_frame(ohbp_channel_buffer_t *channel);

#endif
