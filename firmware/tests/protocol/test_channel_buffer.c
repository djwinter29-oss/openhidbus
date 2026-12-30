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
    TEST_ASSERT_EQUAL(OHBP_FRAME_PARTIAL, ohbp_channel_buffer_receive(&i2c, report, 0));
    frame(report, 3, 0, 10, 0x22);
    TEST_ASSERT_EQUAL(OHBP_FRAME_COMPLETE, ohbp_channel_buffer_receive(&spi, report, 0));
    TEST_ASSERT_EQUAL_UINT16(60, i2c.request_length);
    TEST_ASSERT_EQUAL_HEX8(0x11, i2c.request[0]);
    TEST_ASSERT_EQUAL_HEX8(0x22, spi.request[0]);

    frame(report, 3, 0, 10, 0x33);
    TEST_ASSERT_EQUAL(OHBP_FRAME_COMPLETE, ohbp_channel_buffer_receive(&i2c, report, 0));
    TEST_ASSERT_EQUAL_UINT16(10, i2c.request_length);
    TEST_ASSERT_EQUAL_HEX8(0x33, i2c.request[0]);
    TEST_ASSERT_EQUAL_HEX8(0x22, spi.request[0]);
}

void test_request_frames_ignore_padding_and_reject_invalid_sequences(void)
{
    ohbp_channel_buffer_t channel = {0};
    uint8_t report[OHBP_REPORT_SIZE];

    frame(report, 1, 0, 60, 0x11);
    TEST_ASSERT_EQUAL(OHBP_FRAME_PARTIAL, ohbp_channel_buffer_receive(&channel, report, 0));
    frame(report, 2, 1, 10, 0x7f);
    TEST_ASSERT_EQUAL(OHBP_FRAME_COMPLETE, ohbp_channel_buffer_receive(&channel, report, 0));
    TEST_ASSERT_EQUAL_UINT16(70, channel.request_length);
    TEST_ASSERT_EQUAL_HEX8(0x7f, channel.request[69]);

    ohbp_channel_buffer_reset(&channel);
    frame(report, 1, 0, 60, 0x11);
    TEST_ASSERT_EQUAL(OHBP_FRAME_PARTIAL, ohbp_channel_buffer_receive(&channel, report, 0));
    frame(report, 2, 2, 10, 0x22);
    TEST_ASSERT_EQUAL(OHBP_FRAME_INVALID_WITH_PARTIAL, ohbp_channel_buffer_receive(&channel, report, 0));
    TEST_ASSERT_FALSE(channel.receiving);
    TEST_ASSERT_EQUAL_UINT16(0, channel.request_length);
    TEST_ASSERT_EQUAL(OHBP_FRAME_INVALID, ohbp_channel_buffer_receive(&channel, report, 0));
}

void test_skipped_repeated_and_reversed_indices_discard_partial_request(void)
{
    const uint8_t invalid_indices[] = {3, 1, 0};
    for (unsigned i = 0; i < sizeof(invalid_indices); ++i) {
        ohbp_channel_buffer_t channel = {0};
        uint8_t report[OHBP_REPORT_SIZE];
        frame(report, 1, 0, 60, 0x11);
        TEST_ASSERT_EQUAL(OHBP_FRAME_PARTIAL, ohbp_channel_buffer_receive(&channel, report, 0));
        frame(report, 0, 1, 60, 0x22);
        TEST_ASSERT_EQUAL(OHBP_FRAME_PARTIAL, ohbp_channel_buffer_receive(&channel, report, 0));
        frame(report, 2, invalid_indices[i], 10, 0x33);
        TEST_ASSERT_EQUAL(OHBP_FRAME_INVALID_WITH_PARTIAL,
                          ohbp_channel_buffer_receive(&channel, report, 0));
        TEST_ASSERT_FALSE(channel.receiving);
        TEST_ASSERT_EQUAL_UINT16(0, channel.request_length);
        frame(report, 2, 2, 10, 0x33);
        TEST_ASSERT_EQUAL(OHBP_FRAME_INVALID, ohbp_channel_buffer_receive(&channel, report, 0));
        frame(report, 3, 0, 10, 0x44);
        TEST_ASSERT_EQUAL(OHBP_FRAME_COMPLETE, ohbp_channel_buffer_receive(&channel, report, 0));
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
        TEST_ASSERT_EQUAL(OHBP_FRAME_PARTIAL, ohbp_channel_buffer_receive(&channel, report, 0));
    }
    frame(report, 2, 4, 16, 0x55);
    TEST_ASSERT_EQUAL(OHBP_FRAME_COMPLETE, ohbp_channel_buffer_receive(&channel, report, 0));
    TEST_ASSERT_EQUAL_UINT16(OHBP_MAX_MESSAGE, channel.request_length);

    ohbp_channel_buffer_reset(&channel);
    frame(report, 1, 0, 60, 0);
    TEST_ASSERT_EQUAL(OHBP_FRAME_PARTIAL, ohbp_channel_buffer_receive(&channel, report, 0));
    for (uint8_t index = 1; index < 4; ++index) {
        frame(report, 0, index, 60, 0);
        TEST_ASSERT_EQUAL(OHBP_FRAME_PARTIAL, ohbp_channel_buffer_receive(&channel, report, 0));
    }
    frame(report, 2, 4, 17, 0);
    TEST_ASSERT_EQUAL(OHBP_FRAME_INVALID_WITH_PARTIAL, ohbp_channel_buffer_receive(&channel, report, 0));
    frame(report, 0, 0, 60, 0);
    TEST_ASSERT_EQUAL(OHBP_FRAME_INVALID, ohbp_channel_buffer_receive(&channel, report, 0));
    frame(report, 7, 0, 10, 0);
    TEST_ASSERT_EQUAL(OHBP_FRAME_INVALID, ohbp_channel_buffer_receive(&channel, report, 0));
    frame(report, 1, 0, 59, 0);
    TEST_ASSERT_EQUAL(OHBP_FRAME_INVALID, ohbp_channel_buffer_receive(&channel, report, 0));
}

void test_busy_or_unusable_requests_do_not_replace_admitted_data(void)
{
    ohbp_channel_buffer_t channel = {0};
    uint8_t report[OHBP_REPORT_SIZE];

    frame(report, 3, 0, 9, 1);
    TEST_ASSERT_EQUAL(OHBP_FRAME_DROPPED_REQUEST, ohbp_channel_buffer_receive(&channel, report, 0));
    frame(report, 3, 0, 10, 0);
    TEST_ASSERT_EQUAL(OHBP_FRAME_DROPPED_REQUEST, ohbp_channel_buffer_receive(&channel, report, 0));
    frame(report, 3, 0, 10, 0x11);
    TEST_ASSERT_EQUAL(OHBP_FRAME_COMPLETE, ohbp_channel_buffer_receive(&channel, report, 0));
    TEST_ASSERT_TRUE(channel.busy);
    TEST_ASSERT_TRUE(channel.request_ready);
    frame(report, 3, 0, 10, 0x22);
    TEST_ASSERT_EQUAL(OHBP_FRAME_BUSY, ohbp_channel_buffer_receive(&channel, report, 0));
    TEST_ASSERT_EQUAL_HEX8(0x11, channel.request[0]);
    TEST_ASSERT_EQUAL_UINT16(10, channel.request_length);
}

void test_response_frames_advance_only_when_committed(void)
{
    ohbp_channel_buffer_t channel = {0};
    uint8_t report[OHBP_REPORT_SIZE], again[OHBP_REPORT_SIZE];
    channel.busy = true;
    channel.response_ready = true;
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
    channel.response_ready = true;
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

static void admit(ohbp_channel_buffer_t *channel, uint8_t value, uint64_t now_us)
{
    uint8_t report[OHBP_REPORT_SIZE];
    frame(report, 3, 0, 10, value);
    TEST_ASSERT_EQUAL(OHBP_FRAME_COMPLETE,
                      ohbp_channel_buffer_receive(channel, report, now_us));
}

void test_take_hands_off_an_immutable_copy_only_when_the_gate_is_open(void)
{
    ohbp_channel_buffer_t channel = {0};
    ohbp_channel_request_t request = {0};
    admit(&channel, 0x11, 1234);
    TEST_ASSERT_EQUAL_UINT64(1234, channel.accepted_us);

    TEST_ASSERT_FALSE(ohbp_channel_buffer_take(&channel, false, &request));
    TEST_ASSERT_TRUE(channel.request_ready);
    TEST_ASSERT_TRUE(ohbp_channel_buffer_take(&channel, true, &request));
    TEST_ASSERT_TRUE(channel.busy);
    TEST_ASSERT_TRUE(channel.executing);
    TEST_ASSERT_FALSE(channel.request_ready);
    TEST_ASSERT_EQUAL_UINT16(10, request.length);
    TEST_ASSERT_EQUAL_UINT64(1234, request.accepted_us);
    TEST_ASSERT_FALSE(request.duplicate);

    channel.request[0] = 0x99;
    TEST_ASSERT_EQUAL_HEX8(0x11, request.data[0]);
    TEST_ASSERT_FALSE(ohbp_channel_buffer_take(&channel, true, &request));
}

void test_duplicate_history_is_read_at_handoff(void)
{
    ohbp_channel_buffer_t channel = {0};
    ohbp_channel_request_t request = {0};
    channel.has_last_sequence = true;
    channel.last_sequence = 0x1111;
    admit(&channel, 0x11, 0);
    TEST_ASSERT_TRUE(ohbp_channel_buffer_take(&channel, true, &request));
    TEST_ASSERT_TRUE(request.duplicate);
}

void test_published_response_is_sent_and_final_commit_updates_history(void)
{
    ohbp_channel_buffer_t channel = {0};
    ohbp_channel_request_t request = {0};
    uint8_t report[OHBP_REPORT_SIZE];
    uint8_t response[10] = {0x34, 0x12};
    admit(&channel, 0x11, 0);
    TEST_ASSERT_TRUE(ohbp_channel_buffer_take(&channel, true, &request));
    TEST_ASSERT_FALSE(ohbp_channel_buffer_response_frame(&channel, 0x21, report));

    TEST_ASSERT_TRUE(ohbp_channel_buffer_publish(&channel, request.generation,
                                                 response, sizeof(response)));
    TEST_ASSERT_FALSE(channel.executing);
    TEST_ASSERT_TRUE(channel.busy);
    TEST_ASSERT_TRUE(ohbp_channel_buffer_response_frame(&channel, 0x21, report));
    TEST_ASSERT_TRUE(ohbp_channel_buffer_commit_frame(&channel));
    TEST_ASSERT_FALSE(channel.busy);
    TEST_ASSERT_EQUAL_UINT16(0x1234, channel.last_sequence);
    TEST_ASSERT_FALSE(ohbp_channel_buffer_commit_frame(&channel));
}

void test_session_cutover_fences_old_work_and_defers_new_execution(void)
{
    ohbp_channel_buffer_t channel = {0};
    ohbp_channel_request_t old_request = {0}, new_request = {0};
    uint8_t report[OHBP_REPORT_SIZE];
    uint8_t response[10] = {1, 0};
    channel.has_last_sequence = true;
    admit(&channel, 0x11, 0);
    TEST_ASSERT_TRUE(ohbp_channel_buffer_take(&channel, true, &old_request));

    TEST_ASSERT_TRUE(ohbp_channel_buffer_session_reset(&channel));
    TEST_ASSERT_FALSE(channel.busy);
    TEST_ASSERT_FALSE(channel.has_last_sequence);
    admit(&channel, 0x22, 0);
    TEST_ASSERT_FALSE(ohbp_channel_buffer_take(&channel, true, &new_request));

    TEST_ASSERT_FALSE(ohbp_channel_buffer_publish(&channel, old_request.generation,
                                                  response, sizeof(response)));
    TEST_ASSERT_FALSE(ohbp_channel_buffer_response_frame(&channel, 0x21, report));
    TEST_ASSERT_TRUE(ohbp_channel_buffer_take(&channel, true, &new_request));
    TEST_ASSERT_EQUAL_HEX8(0x22, new_request.data[0]);
    TEST_ASSERT_NOT_EQUAL(old_request.generation, new_request.generation);
}

void test_session_reset_discards_unstarted_old_requests(void)
{
    ohbp_channel_buffer_t channel = {0};
    ohbp_channel_request_t request = {0};
    admit(&channel, 0x11, 0);
    TEST_ASSERT_FALSE(ohbp_channel_buffer_session_reset(&channel));
    TEST_ASSERT_FALSE(ohbp_channel_buffer_take(&channel, true, &request));
}

void test_transport_restriction_clears_partial_and_fences_the_channel(void)
{
    ohbp_channel_buffer_t channel = {0};
    ohbp_channel_request_t request = {0};
    uint8_t report[OHBP_REPORT_SIZE];
    uint8_t response[10] = {1, 0};

    frame(report, 1, 0, 60, 0x11);
    TEST_ASSERT_EQUAL(OHBP_FRAME_PARTIAL, ohbp_channel_buffer_receive(&channel, report, 0));
    ohbp_channel_buffer_restrict(&channel);
    TEST_ASSERT_FALSE(channel.receiving);
    frame(report, 3, 0, 10, 0x22);
    TEST_ASSERT_EQUAL(OHBP_FRAME_RESTRICTED, ohbp_channel_buffer_receive(&channel, report, 0));

    ohbp_channel_buffer_session_reset(&channel);
    admit(&channel, 0x33, 0);
    TEST_ASSERT_TRUE(ohbp_channel_buffer_take(&channel, true, &request));
    ohbp_channel_buffer_restrict(&channel);
    TEST_ASSERT_FALSE(ohbp_channel_buffer_publish(&channel, request.generation,
                                                  response, sizeof(response)));
    TEST_ASSERT_FALSE(channel.executing);
    TEST_ASSERT_FALSE(ohbp_channel_buffer_response_frame(&channel, 0x21, report));

    ohbp_channel_buffer_session_reset(&channel);
    TEST_ASSERT_FALSE(channel.transport_restricted);
}

void test_restriction_discards_an_unstarted_request_and_unsent_response(void)
{
    ohbp_channel_buffer_t channel = {0};
    ohbp_channel_request_t request = {0};
    uint8_t report[OHBP_REPORT_SIZE];
    uint8_t response[10] = {1, 0};
    admit(&channel, 0x11, 0);
    ohbp_channel_buffer_restrict(&channel);
    TEST_ASSERT_FALSE(ohbp_channel_buffer_take(&channel, true, &request));

    ohbp_channel_buffer_session_reset(&channel);
    admit(&channel, 0x22, 0);
    TEST_ASSERT_TRUE(ohbp_channel_buffer_take(&channel, true, &request));
    TEST_ASSERT_TRUE(ohbp_channel_buffer_publish(&channel, request.generation,
                                                 response, sizeof(response)));
    ohbp_channel_buffer_restrict(&channel);
    TEST_ASSERT_FALSE(ohbp_channel_buffer_response_frame(&channel, 0x21, report));
    TEST_ASSERT_FALSE(ohbp_channel_buffer_commit_frame(&channel));
}

void test_suspend_extends_only_unstarted_request_budgets(void)
{
    ohbp_channel_buffer_t waiting = {0}, running = {0};
    ohbp_channel_request_t request = {0};
    admit(&waiting, 0x11, 100);
    admit(&running, 0x22, 100);
    TEST_ASSERT_TRUE(ohbp_channel_buffer_take(&running, true, &request));

    ohbp_channel_buffer_exclude_suspend(&waiting, 50);
    ohbp_channel_buffer_exclude_suspend(&waiting, 25);
    ohbp_channel_buffer_exclude_suspend(&running, 50);
    TEST_ASSERT_EQUAL_UINT64(175, waiting.accepted_us);
    TEST_ASSERT_EQUAL_UINT64(100, running.accepted_us);
}
