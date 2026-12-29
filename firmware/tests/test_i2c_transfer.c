// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "unity.h"
#include "i2c_transfer.h"

typedef struct {
    int write_result;
    int read_result;
    unsigned writes;
    unsigned reads;
    bool write_no_stop;
    bool read_no_stop;
    uint8_t target;
} fake_i2c_t;

static int fake_write(void *context, uint8_t target, const uint8_t *data,
                      uint16_t count, bool no_stop)
{
    fake_i2c_t *fake = context;
    fake->writes++;
    fake->write_no_stop = no_stop;
    fake->target = target;
    TEST_ASSERT_EQUAL_UINT16(3, count);
    TEST_ASSERT_EQUAL_UINT8(0xa1, data[0]);
    return fake->write_result;
}

static int fake_read(void *context, uint8_t target, uint8_t *data,
                     uint16_t count, bool no_stop)
{
    fake_i2c_t *fake = context;
    fake->reads++;
    fake->read_no_stop = no_stop;
    fake->target = target;
    TEST_ASSERT_EQUAL_UINT16(2, count);
    // Even a failed SDK call may have modified its output buffer.
    data[0] = 0xb1;
    data[1] = 0xb2;
    return fake->read_result;
}

static ohbp_i2c_transfer_result_t run(fake_i2c_t *fake, uint16_t writes,
                                      uint16_t reads, uint8_t *rx)
{
    const uint8_t tx[] = {0xa1, 0xa2, 0xa3};
    const ohbp_i2c_transfer_io_t io = {fake, fake_write, fake_read};
    return ohbp_i2c_transfer(&io, 0x52, tx, writes, rx, reads);
}

void test_short_and_zero_write_stop_without_read_or_retry(void)
{
    for (int combined = 0; combined <= 1; ++combined) {
        for (int written = 0; written < 3; written += 2) {
            fake_i2c_t fake = {.write_result = written, .read_result = 2};
            uint8_t rx[2] = {0xcc, 0xcc};
            ohbp_i2c_transfer_result_t result = run(&fake, 3, combined ? 2 : 0, rx);
            TEST_ASSERT_EQUAL_HEX8(0x15, result.status);
            TEST_ASSERT_EQUAL_UINT16(written, result.write_count);
            TEST_ASSERT_EQUAL_UINT16(0, result.read_count);
            TEST_ASSERT_EQUAL_UINT(1, fake.writes);
            TEST_ASSERT_EQUAL_UINT(0, fake.reads);
            TEST_ASSERT_EQUAL(combined, fake.write_no_stop);
            TEST_ASSERT_EQUAL_HEX8(0xcc, rx[0]);
        }
    }
}

void test_negative_write_leaves_progress_unknown_and_never_reads(void)
{
    fake_i2c_t fake = {.write_result = -1};
    uint8_t rx[2];
    ohbp_i2c_transfer_result_t result = run(&fake, 3, 2, rx);
    TEST_ASSERT_EQUAL_HEX8(0x15, result.status);
    TEST_ASSERT_EQUAL_HEX16(0xffff, result.write_count);
    TEST_ASSERT_EQUAL_UINT16(0, result.read_count);
    TEST_ASSERT_EQUAL_UINT(1, fake.writes);
    TEST_ASSERT_EQUAL_UINT(0, fake.reads);
}

void test_negative_read_never_returns_unconfirmed_buffer_contents(void)
{
    for (int combined = 0; combined <= 1; ++combined) {
        fake_i2c_t fake = {.write_result = 3, .read_result = -1};
        uint8_t rx[2] = {0};
        ohbp_i2c_transfer_result_t result = run(&fake, combined ? 3 : 0, 2, rx);
        TEST_ASSERT_EQUAL_HEX8(0x15, result.status);
        TEST_ASSERT_EQUAL_UINT16(combined ? 3 : 0, result.write_count);
        TEST_ASSERT_EQUAL_UINT16(0, result.read_count);
        TEST_ASSERT_EQUAL_UINT(combined, fake.writes);
        TEST_ASSERT_EQUAL_UINT(1, fake.reads);
        TEST_ASSERT_FALSE(fake.read_no_stop);
    }
}

void test_short_read_returns_only_reported_prefix_as_failure(void)
{
    for (int received = 0; received <= 1; ++received) {
        fake_i2c_t fake = {.write_result = 3, .read_result = received};
        uint8_t rx[2] = {0};
        ohbp_i2c_transfer_result_t result = run(&fake, 3, 2, rx);
        TEST_ASSERT_EQUAL_HEX8(0x15, result.status);
        TEST_ASSERT_EQUAL_UINT16(3, result.write_count);
        TEST_ASSERT_EQUAL_UINT16(received, result.read_count);
        if (received) TEST_ASSERT_EQUAL_HEX8(0xb1, rx[0]);
        TEST_ASSERT_EQUAL_UINT(1, fake.reads);
    }
}

void test_successful_write_read_and_combined_transfer(void)
{
    for (int kind = 0; kind < 3; ++kind) {
        fake_i2c_t fake = {.write_result = 3, .read_result = 2};
        uint8_t rx[2] = {0};
        bool write = kind != 1;
        bool read = kind != 0;
        ohbp_i2c_transfer_result_t result = run(&fake, write ? 3 : 0, read ? 2 : 0, rx);
        TEST_ASSERT_EQUAL_HEX8(0, result.status);
        TEST_ASSERT_EQUAL_UINT16(write ? 3 : 0, result.write_count);
        TEST_ASSERT_EQUAL_UINT16(read ? 2 : 0, result.read_count);
        TEST_ASSERT_EQUAL_UINT(write, fake.writes);
        TEST_ASSERT_EQUAL_UINT(read, fake.reads);
        TEST_ASSERT_EQUAL_UINT8(0x52, fake.target);
        if (write) TEST_ASSERT_EQUAL(read, fake.write_no_stop);
        if (read) {
            TEST_ASSERT_FALSE(fake.read_no_stop);
            TEST_ASSERT_EQUAL_HEX8(0xb1, rx[0]);
            TEST_ASSERT_EQUAL_HEX8(0xb2, rx[1]);
        }
    }
}
