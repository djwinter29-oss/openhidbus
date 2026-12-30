// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "unity.h"
#include "i2c_transfer.h"

typedef struct {
    ohbp_i2c_message_t write_result;
    ohbp_i2c_message_t read_result;
    unsigned writes;
    unsigned reads;
    bool write_no_stop;
    bool read_no_stop;
    uint8_t target;
} fake_i2c_t;

static const ohbp_i2c_message_t WROTE = {OHBP_I2C_ABORT_NONE, 3, true};
static const ohbp_i2c_message_t READ = {OHBP_I2C_ABORT_NONE, 2, true};

static ohbp_i2c_message_t fake_write(void *context, uint8_t target,
                                     const uint8_t *data, uint16_t count,
                                     bool no_stop)
{
    fake_i2c_t *fake = context;
    fake->writes++;
    fake->write_no_stop = no_stop;
    fake->target = target;
    TEST_ASSERT_EQUAL_UINT16(3, count);
    TEST_ASSERT_EQUAL_UINT8(0xa1, data[0]);
    return fake->write_result;
}

static ohbp_i2c_message_t fake_read(void *context, uint8_t target,
                                    uint8_t *data, uint16_t count,
                                    bool no_stop)
{
    fake_i2c_t *fake = context;
    fake->reads++;
    fake->read_no_stop = no_stop;
    fake->target = target;
    TEST_ASSERT_EQUAL_UINT16(2, count);
    // Even a failed read may have modified its output buffer.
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

static void assert_result(ohbp_i2c_transfer_result_t result, uint8_t status,
                          uint16_t write_count, uint16_t read_count)
{
    TEST_ASSERT_EQUAL_HEX8(status, result.status);
    TEST_ASSERT_EQUAL_HEX16(write_count, result.write_count);
    TEST_ASSERT_EQUAL_UINT16(read_count, result.read_count);
}

void test_write_failure_reports_status_and_progress_without_reading(void)
{
    const struct {
        ohbp_i2c_message_t message;
        uint8_t status;
        uint16_t write_count;
    } cases[] = {
        {{OHBP_I2C_ABORT_ADDRESS_NACK, 0, true}, 0x10, 0},
        {{OHBP_I2C_ABORT_DATA_NACK, 2, true}, 0x11, 2},
        {{OHBP_I2C_ABORT_ARBITRATION_LOST, 1, true}, 0x12, 1},
        {{OHBP_I2C_ABORT_OTHER, 1, true}, 0x14, 1},
        {{OHBP_I2C_ABORT_TIMEOUT, 1, false}, 0x15, 1},
        {{OHBP_I2C_ABORT_TIMEOUT, 1, true}, 0x15, 1},
        {{OHBP_I2C_ABORT_DATA_NACK, 1, false}, 0x15, 1},
        {{OHBP_I2C_ABORT_OTHER, 3, true}, 0x14, 0xffff},
    };
    for (unsigned i = 0; i < sizeof cases / sizeof cases[0]; ++i) {
        for (int combined = 0; combined <= 1; ++combined) {
            fake_i2c_t fake = {.write_result = cases[i].message, .read_result = READ};
            uint8_t rx[2] = {0xcc, 0xcc};
            ohbp_i2c_transfer_result_t result = run(&fake, 3, combined ? 2 : 0, rx);
            assert_result(result, cases[i].status, cases[i].write_count, 0);
            TEST_ASSERT_EQUAL_UINT(1, fake.writes);
            TEST_ASSERT_EQUAL_UINT(0, fake.reads);
            TEST_ASSERT_EQUAL(combined, fake.write_no_stop);
            TEST_ASSERT_EQUAL_HEX8(0xcc, rx[0]);
        }
    }
}

void test_read_address_nack_after_write_keeps_full_write_count(void)
{
    fake_i2c_t fake = {.write_result = WROTE,
                       .read_result = {OHBP_I2C_ABORT_ADDRESS_NACK, 0, true}};
    uint8_t rx[2] = {0};
    assert_result(run(&fake, 3, 2, rx), 0x10, 3, 0);
    TEST_ASSERT_FALSE(fake.read_no_stop);
}

void test_read_failure_returns_only_the_reliable_prefix(void)
{
    const struct {
        ohbp_i2c_message_t message;
        uint8_t status;
        uint16_t read_count;
    } cases[] = {
        {{OHBP_I2C_ABORT_ARBITRATION_LOST, 1, true}, 0x12, 1},
        {{OHBP_I2C_ABORT_OTHER, 0, true}, 0x14, 0},
        {{OHBP_I2C_ABORT_TIMEOUT, 1, false}, 0x15, 1},
        {{OHBP_I2C_ABORT_OTHER, 2, true}, 0x14, 0},
        {{OHBP_I2C_ABORT_NONE, 1, true}, 0x14, 1},
    };
    for (unsigned i = 0; i < sizeof cases / sizeof cases[0]; ++i) {
        for (int combined = 0; combined <= 1; ++combined) {
            fake_i2c_t fake = {.write_result = WROTE, .read_result = cases[i].message};
            uint8_t rx[2] = {0};
            ohbp_i2c_transfer_result_t result = run(&fake, combined ? 3 : 0, 2, rx);
            assert_result(result, cases[i].status, combined ? 3 : 0, cases[i].read_count);
            TEST_ASSERT_EQUAL_UINT(combined, fake.writes);
            TEST_ASSERT_EQUAL_UINT(1, fake.reads);
        }
    }
}

void test_successful_write_read_and_combined_transfer(void)
{
    for (int kind = 0; kind < 3; ++kind) {
        bool write = kind != 1;
        bool read = kind != 0;
        // A write that keeps the bus for a repeated START has not released it.
        ohbp_i2c_message_t wrote = {OHBP_I2C_ABORT_NONE, 3, !read};
        fake_i2c_t fake = {.write_result = wrote, .read_result = READ};
        uint8_t rx[2] = {0};
        ohbp_i2c_transfer_result_t result = run(&fake, write ? 3 : 0, read ? 2 : 0, rx);
        assert_result(result, 0, write ? 3 : 0, read ? 2 : 0);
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
