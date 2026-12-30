// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#ifndef OHBP_CHANNEL_BUFFER_H
#define OHBP_CHANNEL_BUFFER_H

#include <stdbool.h>
#include <stdint.h>

#include "protocol/ohbp_wire.h"

typedef enum {
    OHBP_FRAME_PARTIAL,
    OHBP_FRAME_COMPLETE,
    OHBP_FRAME_INVALID,
    OHBP_FRAME_INVALID_WITH_PARTIAL,
    OHBP_FRAME_DROPPED_REQUEST,
    OHBP_FRAME_BUSY,
    OHBP_FRAME_RESTRICTED,
} ohbp_frame_result_t;

/*
 * Shared handoff state for one channel. The USB-owner task assembles Output,
 * schedules Input and owns duplicate history; the channel task takes an
 * immutable copy of an admitted request and publishes a privately prepared
 * response. Callers serialize every function below with one short lock.
 */
typedef struct {
    uint8_t request[OHBP_MAX_MESSAGE];
    uint16_t request_length;
    uint8_t expected_index;
    bool receiving;
    bool busy;
    bool request_ready;
    bool executing;
    bool response_ready;
    bool transport_restricted;
    uint32_t generation;
    uint64_t accepted_us;
    uint8_t response[OHBP_MAX_MESSAGE];
    uint16_t response_length;
    uint16_t response_sent;
    uint16_t last_sequence;
    uint16_t pending_sequence;
    bool has_last_sequence;
} ohbp_channel_buffer_t;

/* A request copied out of the shared buffer for one channel task. */
typedef struct {
    uint8_t data[OHBP_MAX_MESSAGE];
    uint16_t length;
    bool duplicate;
    uint32_t generation;
    uint64_t accepted_us;
} ohbp_channel_request_t;

void ohbp_channel_buffer_reset(ohbp_channel_buffer_t *channel);
/* Start a new session generation. Returns true if old work is still
 * executing; its later result is fenced by the generation change. */
bool ohbp_channel_buffer_session_reset(ohbp_channel_buffer_t *channel);
ohbp_frame_result_t ohbp_channel_buffer_receive(ohbp_channel_buffer_t *channel,
                                                const uint8_t report[OHBP_REPORT_SIZE],
                                                uint64_t now_us);
/* Take the admitted request for execution when the gate is open. */
bool ohbp_channel_buffer_take(ohbp_channel_buffer_t *channel, bool gate_open,
                              ohbp_channel_request_t *request);
/* Publish a prepared response for the generation that took the request.
 * Returns false, without publishing, if a session cutover or transport
 * restriction fenced it. */
bool ohbp_channel_buffer_publish(ohbp_channel_buffer_t *channel,
                                 uint32_t generation, const uint8_t *response,
                                 uint16_t length);
/* Apply an adapter-side transport failure until the session ends. */
void ohbp_channel_buffer_restrict(ohbp_channel_buffer_t *channel);
/* Exclude a suspended interval from an admitted but unstarted request. */
void ohbp_channel_buffer_exclude_suspend(ohbp_channel_buffer_t *channel,
                                         uint64_t suspended_us);
bool ohbp_channel_buffer_response_frame(const ohbp_channel_buffer_t *channel,
                                        uint8_t report_id,
                                        uint8_t report[OHBP_REPORT_SIZE]);
/* Commit the current response frame only after backend acceptance.
 * Returns true when that frame is the final one. */
bool ohbp_channel_buffer_commit_frame(ohbp_channel_buffer_t *channel);

#endif
