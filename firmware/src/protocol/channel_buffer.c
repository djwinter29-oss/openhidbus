// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "channel_buffer.h"

#include <string.h>

void ohbp_channel_buffer_reset(ohbp_channel_buffer_t *channel)
{
    memset(channel, 0, sizeof(*channel));
}

bool ohbp_channel_buffer_session_reset(ohbp_channel_buffer_t *channel)
{
    bool executing = channel->executing;
    uint32_t generation = channel->generation + 1u;
    memset(channel, 0, sizeof(*channel));
    channel->executing = executing;
    channel->generation = generation;
    return executing;
}

static ohbp_frame_result_t discard_frame(ohbp_channel_buffer_t *channel)
{
    ohbp_frame_result_t result = channel->receiving
                                     ? OHBP_FRAME_INVALID_WITH_PARTIAL
                                     : OHBP_FRAME_INVALID;
    channel->request_length = 0;
    channel->receiving = false;
    return result;
}

ohbp_frame_result_t ohbp_channel_buffer_receive(ohbp_channel_buffer_t *channel,
                                                const uint8_t report[OHBP_REPORT_SIZE],
                                                uint64_t now_us)
{
    if (channel->transport_restricted) return OHBP_FRAME_RESTRICTED;
    if (channel->busy) return OHBP_FRAME_BUSY;

    uint8_t flags = report[1];
    uint8_t index = report[2];
    uint8_t length = report[3];
    bool start = (flags & 0x01u) != 0;
    bool end = (flags & 0x02u) != 0;

    if ((flags & 0xfcu) != 0 || length == 0 || length > OHBP_FRAME_DATA_SIZE ||
        (length < OHBP_FRAME_DATA_SIZE && !end) ||
        (start && index != 0) || (!start && index == 0)) {
        return discard_frame(channel);
    }

    uint16_t previous_length = start ? 0 : channel->request_length;
    if ((!start && (!channel->receiving || index != channel->expected_index)) ||
        length > OHBP_MAX_MESSAGE - previous_length ||
        (!end && length == OHBP_MAX_MESSAGE - previous_length)) {
        return discard_frame(channel);
    }

    if (start) {
        channel->request_length = 0;
    }
    memcpy(&channel->request[channel->request_length], &report[4], length);
    channel->request_length += length;
    channel->receiving = !end;
    channel->expected_index = (uint8_t)(index + 1u);
    if (!end) return OHBP_FRAME_PARTIAL;
    if (channel->request_length < 10 ||
        (channel->request[0] == 0 && channel->request[1] == 0)) {
        channel->request_length = 0;
        return OHBP_FRAME_DROPPED_REQUEST;
    }
    channel->busy = true;
    channel->request_ready = true;
    channel->accepted_us = now_us;
    return OHBP_FRAME_COMPLETE;
}

bool ohbp_channel_buffer_take(ohbp_channel_buffer_t *channel, bool gate_open,
                              ohbp_channel_request_t *request)
{
    if (!gate_open || !channel->request_ready || channel->executing ||
        channel->transport_restricted) {
        return false;
    }
    uint16_t sequence = (uint16_t)channel->request[0] |
                        ((uint16_t)channel->request[1] << 8);
    memcpy(request->data, channel->request, channel->request_length);
    request->length = channel->request_length;
    request->duplicate =
        channel->has_last_sequence && sequence == channel->last_sequence;
    request->generation = channel->generation;
    request->accepted_us = channel->accepted_us;
    channel->request_ready = false;
    channel->request_length = 0;
    channel->executing = true;
    return true;
}

bool ohbp_channel_buffer_publish(ohbp_channel_buffer_t *channel,
                                 uint32_t generation, const uint8_t *response,
                                 uint16_t length)
{
    channel->executing = false;
    if (generation != channel->generation || channel->transport_restricted ||
        length < 2u || length > OHBP_MAX_MESSAGE) {
        return false;
    }
    memcpy(channel->response, response, length);
    channel->response_length = length;
    channel->response_sent = 0;
    channel->pending_sequence =
        (uint16_t)response[0] | ((uint16_t)response[1] << 8);
    channel->response_ready = true;
    return true;
}

void ohbp_channel_buffer_restrict(ohbp_channel_buffer_t *channel)
{
    channel->transport_restricted = true;
    channel->receiving = false;
    channel->request_ready = false;
    channel->request_length = 0;
    channel->response_ready = false;
    channel->response_length = 0;
    channel->response_sent = 0;
}

void ohbp_channel_buffer_exclude_suspend(ohbp_channel_buffer_t *channel,
                                         uint64_t suspended_us)
{
    if (channel->request_ready) channel->accepted_us += suspended_us;
}

bool ohbp_channel_buffer_response_frame(const ohbp_channel_buffer_t *channel,
                                        uint8_t report_id,
                                        uint8_t report[OHBP_REPORT_SIZE])
{
    if (!channel->busy || !channel->response_ready ||
        channel->transport_restricted || channel->response_length == 0 ||
        channel->response_sent >= channel->response_length ||
        channel->response_length > OHBP_MAX_MESSAGE) {
        return false;
    }

    uint16_t remaining = channel->response_length - channel->response_sent;
    uint8_t length = remaining > OHBP_FRAME_DATA_SIZE ? OHBP_FRAME_DATA_SIZE : (uint8_t)remaining;
    memset(report, 0, OHBP_REPORT_SIZE);
    report[0] = report_id;
    report[1] = (uint8_t)((channel->response_sent == 0 ? 0x01u : 0u) |
                          (length == remaining ? 0x02u : 0u));
    report[2] = (uint8_t)(channel->response_sent / OHBP_FRAME_DATA_SIZE);
    report[3] = length;
    memcpy(&report[4], &channel->response[channel->response_sent], length);
    return true;
}

bool ohbp_channel_buffer_commit_frame(ohbp_channel_buffer_t *channel)
{
    if (!channel->response_ready) return false;
    uint16_t remaining = channel->response_length - channel->response_sent;
    channel->response_sent += remaining > OHBP_FRAME_DATA_SIZE ? OHBP_FRAME_DATA_SIZE : remaining;
    if (channel->response_sent != channel->response_length) {
        return false;
    }
    channel->last_sequence = channel->pending_sequence;
    channel->has_last_sequence = true;
    channel->busy = false;
    channel->response_ready = false;
    channel->response_length = 0;
    channel->response_sent = 0;
    return true;
}
