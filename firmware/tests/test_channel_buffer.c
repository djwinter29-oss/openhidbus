// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "unity.h"
#include "channel_buffer.h"

#include <string.h>

static void frame(uint8_t report[OHBP_REPORT_SIZE], uint8_t flags,
                  uint8_t index, uint8_t length, uint8_t value)
{
    memset(report, value, OHBP_REPORT_SIZE);
    report[0] = 0x21;
    report[1] = flags;
    report[2] = index;
    report[3] = length;
}

void test_channel_requests_are_isolated_and_starts_replace_partial_messages(void)
{
    ohbp_channel_buffer_t i2c = {0}, spi = {0};
    uint8_t report[OHBP_REPORT_SIZE];

    frame(report, 1, 0, 60, 0x11);
    TEST_ASSERT_EQUAL(OHBP_FRAME_PARTIAL, ohbp_channel_buffer_receive(&i2c, report));
    frame(report, 3, 0, 10, 0x22);
    TEST_ASSERT_EQUAL(OHBP_FRAME_COMPLETE, ohbp_channel_buffer_receive(&spi, report));
    TEST_ASSERT_EQUAL_UINT16(60, i2c.request_length);
    TEST_ASSERT_EQUAL_HEX8(0x11, i2c.request[0]);
    TEST_ASSERT_EQUAL_HEX8(0x22, spi.request[0]);

    frame(report, 3, 0, 10, 0x33);
    TEST_ASSERT_EQUAL(OHBP_FRAME_COMPLETE, ohbp_channel_buffer_receive(&i2c, report));
    TEST_ASSERT_EQUAL_UINT16(10, i2c.request_length);
    TEST_ASSERT_EQUAL_HEX8(0x33, i2c.request[0]);
    TEST_ASSERT_EQUAL_HEX8(0x22, spi.request[0]);
}

void test_request_frames_ignore_padding_and_reject_invalid_sequences(void)
{
    ohbp_channel_buffer_t channel = {0};
    uint8_t report[OHBP_REPORT_SIZE];

    frame(report, 1, 0, 60, 0x11);
    TEST_ASSERT_EQUAL(OHBP_FRAME_PARTIAL, ohbp_channel_buffer_receive(&channel, report));
    frame(report, 2, 1, 10, 0x7f);
    TEST_ASSERT_EQUAL(OHBP_FRAME_COMPLETE, ohbp_channel_buffer_receive(&channel, report));
    TEST_ASSERT_EQUAL_UINT16(70, channel.request_length);
    TEST_ASSERT_EQUAL_HEX8(0x7f, channel.request[69]);

    ohbp_channel_buffer_reset(&channel);
    frame(report, 1, 0, 60, 0x11);
    TEST_ASSERT_EQUAL(OHBP_FRAME_PARTIAL, ohbp_channel_buffer_receive(&channel, report));
    frame(report, 2, 2, 10, 0x22);
    TEST_ASSERT_EQUAL(OHBP_FRAME_INVALID_WITH_PARTIAL, ohbp_channel_buffer_receive(&channel, report));
    TEST_ASSERT_FALSE(channel.receiving);
    TEST_ASSERT_EQUAL_UINT16(0, channel.request_length);
    TEST_ASSERT_EQUAL(OHBP_FRAME_INVALID, ohbp_channel_buffer_receive(&channel, report));
}

void test_skipped_repeated_and_reversed_indices_discard_partial_request(void)
{
    const uint8_t invalid_indices[] = {3, 1, 0};
    for (unsigned i = 0; i < sizeof(invalid_indices); ++i) {
        ohbp_channel_buffer_t channel = {0};
        uint8_t report[OHBP_REPORT_SIZE];
        frame(report, 1, 0, 60, 0x11);
        TEST_ASSERT_EQUAL(OHBP_FRAME_PARTIAL, ohbp_channel_buffer_receive(&channel, report));
        frame(report, 0, 1, 60, 0x22);
        TEST_ASSERT_EQUAL(OHBP_FRAME_PARTIAL, ohbp_channel_buffer_receive(&channel, report));
        frame(report, 2, invalid_indices[i], 10, 0x33);
        TEST_ASSERT_EQUAL(OHBP_FRAME_INVALID_WITH_PARTIAL,
                          ohbp_channel_buffer_receive(&channel, report));
        TEST_ASSERT_FALSE(channel.receiving);
        TEST_ASSERT_EQUAL_UINT16(0, channel.request_length);
        frame(report, 2, 2, 10, 0x33);
        TEST_ASSERT_EQUAL(OHBP_FRAME_INVALID, ohbp_channel_buffer_receive(&channel, report));
        frame(report, 3, 0, 10, 0x44);
        TEST_ASSERT_EQUAL(OHBP_FRAME_COMPLETE, ohbp_channel_buffer_receive(&channel, report));
        TEST_ASSERT_EQUAL_HEX8(0x44, channel.request[0]);
    }
}

void test_request_capacity_and_invalid_frame_boundaries(void)
{
    ohbp_channel_buffer_t channel = {0};
    uint8_t report[OHBP_REPORT_SIZE];

    for (uint8_t index = 0; index < 4; ++index) {
        frame(report, index == 0 ? 1 : 0, index, 60, index);
        if (index == 0) report[4] = 1;
        TEST_ASSERT_EQUAL(OHBP_FRAME_PARTIAL, ohbp_channel_buffer_receive(&channel, report));
    }
    frame(report, 2, 4, 16, 0x55);
    TEST_ASSERT_EQUAL(OHBP_FRAME_COMPLETE, ohbp_channel_buffer_receive(&channel, report));
    TEST_ASSERT_EQUAL_UINT16(OHBP_MAX_MESSAGE, channel.request_length);

    ohbp_channel_buffer_reset(&channel);
    frame(report, 1, 0, 60, 0);
    TEST_ASSERT_EQUAL(OHBP_FRAME_PARTIAL, ohbp_channel_buffer_receive(&channel, report));
    for (uint8_t index = 1; index < 4; ++index) {
        frame(report, 0, index, 60, 0);
        TEST_ASSERT_EQUAL(OHBP_FRAME_PARTIAL, ohbp_channel_buffer_receive(&channel, report));
    }
    frame(report, 2, 4, 17, 0);
    TEST_ASSERT_EQUAL(OHBP_FRAME_INVALID_WITH_PARTIAL, ohbp_channel_buffer_receive(&channel, report));
    frame(report, 0, 0, 60, 0);
    TEST_ASSERT_EQUAL(OHBP_FRAME_INVALID, ohbp_channel_buffer_receive(&channel, report));
    frame(report, 7, 0, 10, 0);
    TEST_ASSERT_EQUAL(OHBP_FRAME_INVALID, ohbp_channel_buffer_receive(&channel, report));
    frame(report, 1, 0, 59, 0);
    TEST_ASSERT_EQUAL(OHBP_FRAME_INVALID, ohbp_channel_buffer_receive(&channel, report));
}

void test_busy_or_unusable_requests_do_not_replace_admitted_data(void)
{
    ohbp_channel_buffer_t channel = {0};
    uint8_t report[OHBP_REPORT_SIZE];

    frame(report, 3, 0, 9, 1);
    TEST_ASSERT_EQUAL(OHBP_FRAME_DROPPED_REQUEST, ohbp_channel_buffer_receive(&channel, report));
    frame(report, 3, 0, 10, 0);
    TEST_ASSERT_EQUAL(OHBP_FRAME_DROPPED_REQUEST, ohbp_channel_buffer_receive(&channel, report));
    frame(report, 3, 0, 10, 0x11);
    TEST_ASSERT_EQUAL(OHBP_FRAME_COMPLETE, ohbp_channel_buffer_receive(&channel, report));
    TEST_ASSERT_TRUE(channel.busy);
    TEST_ASSERT_TRUE(channel.request_ready);
    frame(report, 3, 0, 10, 0x22);
    TEST_ASSERT_EQUAL(OHBP_FRAME_BUSY, ohbp_channel_buffer_receive(&channel, report));
    TEST_ASSERT_EQUAL_HEX8(0x11, channel.request[0]);
    TEST_ASSERT_EQUAL_UINT16(10, channel.request_length);
}

void test_response_frames_advance_only_when_committed(void)
{
    ohbp_channel_buffer_t channel = {0};
    uint8_t report[OHBP_REPORT_SIZE], again[OHBP_REPORT_SIZE];
    channel.busy = true;
    channel.pending_sequence = 42;
    channel.response_length = 65;
    memset(channel.response, 0x5a, channel.response_length);

    TEST_ASSERT_TRUE(ohbp_channel_buffer_response_frame(&channel, 0x41, report));
    TEST_ASSERT_TRUE(ohbp_channel_buffer_response_frame(&channel, 0x41, again));
    TEST_ASSERT_EQUAL_MEMORY(report, again, sizeof(report));
    TEST_ASSERT_EQUAL_HEX8(1, report[1]);
    TEST_ASSERT_EQUAL_UINT8(60, report[3]);
    TEST_ASSERT_FALSE(ohbp_channel_buffer_commit_frame(&channel));
    TEST_ASSERT_TRUE(channel.busy);
    TEST_ASSERT_FALSE(channel.has_last_sequence);

    TEST_ASSERT_TRUE(ohbp_channel_buffer_response_frame(&channel, 0x41, report));
    TEST_ASSERT_EQUAL_HEX8(2, report[1]);
    TEST_ASSERT_EQUAL_UINT8(1, report[2]);
    TEST_ASSERT_EQUAL_UINT8(5, report[3]);
    TEST_ASSERT_EQUAL_HEX8(0, report[9]);
    TEST_ASSERT_TRUE(ohbp_channel_buffer_commit_frame(&channel));
    TEST_ASSERT_FALSE(channel.busy);
    TEST_ASSERT_TRUE(channel.has_last_sequence);
    TEST_ASSERT_EQUAL_UINT16(42, channel.last_sequence);
    TEST_ASSERT_FALSE(ohbp_channel_buffer_response_frame(&channel, 0x41, report));
}

void test_maximum_response_is_framed_without_crossing_buffer_bounds(void)
{
    ohbp_channel_buffer_t channel = {0};
    uint8_t report[OHBP_REPORT_SIZE];
    channel.busy = true;
    channel.pending_sequence = 7;
    channel.response_length = OHBP_MAX_MESSAGE;
    for (uint16_t i = 0; i < OHBP_MAX_MESSAGE; ++i) {
        channel.response[i] = (uint8_t)i;
    }

    for (uint8_t index = 0; index < 5; ++index) {
        uint8_t length = index == 4 ? 16 : 60;
        TEST_ASSERT_TRUE(ohbp_channel_buffer_response_frame(&channel, 0x21, report));
        TEST_ASSERT_EQUAL_HEX8(0x21, report[0]);
        TEST_ASSERT_EQUAL_HEX8(index == 0 ? 1 : (index == 4 ? 2 : 0), report[1]);
        TEST_ASSERT_EQUAL_UINT8(index, report[2]);
        TEST_ASSERT_EQUAL_UINT8(length, report[3]);
        TEST_ASSERT_EQUAL_MEMORY(&channel.response[index * 60], &report[4], length);
        TEST_ASSERT_EQUAL(index == 4, ohbp_channel_buffer_commit_frame(&channel));
    }
    TEST_ASSERT_FALSE(channel.busy);
    TEST_ASSERT_EQUAL_UINT16(7, channel.last_sequence);
}

void test_session_reset_clears_only_the_selected_channel(void)
{
    ohbp_channel_buffer_t a = {0}, b = {0};
    a.busy = b.busy = true;
    a.receiving = b.receiving = true;
    a.request_length = b.request_length = 60;
    a.has_last_sequence = b.has_last_sequence = true;

    ohbp_channel_buffer_reset(&a);
    TEST_ASSERT_FALSE(a.busy);
    TEST_ASSERT_FALSE(a.receiving);
    TEST_ASSERT_EQUAL_UINT16(0, a.request_length);
    TEST_ASSERT_FALSE(a.has_last_sequence);
    TEST_ASSERT_TRUE(b.busy);
    TEST_ASSERT_TRUE(b.receiving);
    TEST_ASSERT_EQUAL_UINT16(60, b.request_length);
    TEST_ASSERT_TRUE(b.has_last_sequence);
}

typedef struct {
    unsigned calls;
    uint16_t length;
    uint8_t first_byte;
    bool duplicate;
} dispatch_capture_t;

static void capture_request(void *context, const uint8_t *request,
                            uint16_t length, bool duplicate)
{
    dispatch_capture_t *capture = context;
    capture->calls++;
    capture->length = length;
    capture->first_byte = request[0];
    capture->duplicate = duplicate;
}

void test_dispatch_blocks_pending_work_when_rebooting(void)
{
    ohbp_channel_buffer_t channel = {0};
    dispatch_capture_t capture = {0};
    uint8_t report[OHBP_REPORT_SIZE];
    frame(report, 3, 0, 10, 0x11);
    TEST_ASSERT_EQUAL(OHBP_FRAME_COMPLETE,
                      ohbp_channel_buffer_receive(&channel, report));

    ohbp_channel_buffer_dispatch(&channel, false, capture_request, &capture);
    TEST_ASSERT_EQUAL_UINT(0, capture.calls);
    TEST_ASSERT_TRUE(channel.request_ready);
    TEST_ASSERT_EQUAL_UINT16(10, channel.request_length);

    ohbp_channel_buffer_dispatch(&channel, true, capture_request, &capture);
    TEST_ASSERT_EQUAL_UINT(1, capture.calls);
    TEST_ASSERT_EQUAL_UINT16(10, capture.length);
    TEST_ASSERT_EQUAL_HEX8(0x11, capture.first_byte);
    TEST_ASSERT_FALSE(capture.duplicate);
    TEST_ASSERT_FALSE(channel.request_ready);
    TEST_ASSERT_EQUAL_UINT16(0, channel.request_length);
    ohbp_channel_buffer_dispatch(&channel, true, capture_request, &capture);
    TEST_ASSERT_EQUAL_UINT(1, capture.calls);
}

void test_dispatch_preserves_duplicate_sequence_detection(void)
{
    ohbp_channel_buffer_t channel = {0};
    dispatch_capture_t capture = {0};
    uint8_t report[OHBP_REPORT_SIZE];
    channel.has_last_sequence = true;
    channel.last_sequence = 0x1111;
    frame(report, 3, 0, 10, 0x11);
    TEST_ASSERT_EQUAL(OHBP_FRAME_COMPLETE,
                      ohbp_channel_buffer_receive(&channel, report));

    ohbp_channel_buffer_dispatch(&channel, true, capture_request, &capture);
    TEST_ASSERT_EQUAL_UINT(1, capture.calls);
    TEST_ASSERT_TRUE(capture.duplicate);
}
