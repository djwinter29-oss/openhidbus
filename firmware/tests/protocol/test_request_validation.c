// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "unity.h"
#include "request_validation.h"

#include <string.h>

static void set_u16(uint8_t *p, uint16_t value)
{
    p[0] = (uint8_t)value;
    p[1] = (uint8_t)(value >> 8);
}

static void set_u32(uint8_t *p, uint32_t value)
{
    p[0] = (uint8_t)value;
    p[1] = (uint8_t)(value >> 8);
    p[2] = (uint8_t)(value >> 16);
    p[3] = (uint8_t)(value >> 24);
}

static void make_request(uint8_t request[64], uint8_t command)
{
    memset(request, 0, 64);
    request[0] = 1;
    request[2] = command;
}

static uint8_t validate_i2c(const uint8_t *request, uint16_t length,
                            uint8_t state, uint8_t clock_set)
{
    return ohbp_validate_i2c_request(request, length, state, clock_set,
                                     125000000u, true);
}

static uint8_t validate_spi(const uint8_t *request, uint16_t length,
                            uint8_t state, uint8_t clock_set)
{
    return ohbp_validate_spi_request(request, length, state, clock_set, true);
}

void test_reset_callback_does_not_restart_an_existing_reboot(void)
{
    uint8_t report[63] = {1};
    TEST_ASSERT_TRUE(ohbp_should_start_reboot(false, report, sizeof(report)));
    TEST_ASSERT_FALSE(ohbp_should_start_reboot(true, report, sizeof(report)));
    TEST_ASSERT_FALSE(ohbp_should_start_reboot(false, report, sizeof(report) - 1));
    report[0] = 0;
    TEST_ASSERT_FALSE(ohbp_should_start_reboot(false, report, sizeof(report)));
    report[0] = 1;
    report[62] = 1;
    TEST_ASSERT_FALSE(ohbp_should_start_reboot(false, report, sizeof(report)));
}

void test_inhibited_reset_requires_board_safety_assurance(void)
{
    uint8_t request[64];

    make_request(request, 0x22);
    TEST_ASSERT_EQUAL_UINT8(0x0a, ohbp_validate_i2c_request(
        request, 10, 1, 1, 125000000u, false));
    TEST_ASSERT_EQUAL_UINT8(0x00, ohbp_validate_i2c_request(
        request, 10, 1, 1, 125000000u, true));

    make_request(request, 0x42);
    TEST_ASSERT_EQUAL_UINT8(0x0a, ohbp_validate_spi_request(
        request, 10, 1, 1, false));
    TEST_ASSERT_EQUAL_UINT8(0x00, ohbp_validate_spi_request(
        request, 10, 1, 1, true));
}

void test_i2c_validation_precedes_channel_state_gates(void)
{
    uint8_t request[64];

    make_request(request, 0x21);
    TEST_ASSERT_EQUAL_UINT8(0x01,
                            validate_i2c(request, 13, 1, 0));
    set_u32(&request[10], 0);
    TEST_ASSERT_EQUAL_UINT8(0x05,
                            validate_i2c(request, 14, 1, 0));

    set_u32(&request[10], 24999);
    TEST_ASSERT_EQUAL_UINT8(0x04,
                            validate_i2c(request, 14, 0, 0));
    TEST_ASSERT_EQUAL_UINT8(0x04,
                            validate_i2c(request, 14, 3, 0));

    set_u32(&request[10], 25000);
    set_u16(&request[8], 0x1234);
    TEST_ASSERT_EQUAL_UINT8(0x00,
                            validate_i2c(request, 14, 3, 0));
    set_u32(&request[10], 27000);
    TEST_ASSERT_EQUAL_UINT8(0x04,
                            validate_i2c(request, 14, 0, 1));

    make_request(request, 0x20);
    set_u16(&request[4], 1);
    set_u16(&request[8], 0x50);
    request[10] = 0xaa;
    TEST_ASSERT_EQUAL_UINT8(0x01,
                            validate_i2c(request, 10, 1, 0));
    TEST_ASSERT_EQUAL_UINT8(0x0a,
                            validate_i2c(request, 11, 1, 0));
    TEST_ASSERT_EQUAL_UINT8(0x0b,
                            validate_i2c(request, 11, 3, 0));

    set_u16(&request[4], 55);
    TEST_ASSERT_EQUAL_UINT8(0x06,
                            validate_i2c(request, 65, 1, 0));
}

void test_i2c_clock_and_reset_echo_targets_are_not_validation_errors(void)
{
    uint8_t request[64];

    make_request(request, 0x21);
    set_u32(&request[10], 100000);
    set_u16(&request[8], 0x4321);
    TEST_ASSERT_EQUAL_UINT8(0x00,
                            validate_i2c(request, 14, 3, 0));
    TEST_ASSERT_EQUAL_UINT8(0x0a,
                            validate_i2c(request, 14, 1, 0));

    make_request(request, 0x22);
    set_u16(&request[8], 0x4321);
    TEST_ASSERT_EQUAL_UINT8(0x00,
                            validate_i2c(request, 10, 1, 0));
    TEST_ASSERT_EQUAL_UINT8(0x0a,
                            validate_i2c(request, 10, 2, 0));
}

void test_i2c_clock_rate_preflight_requires_exact_nominal_rate(void)
{
    TEST_ASSERT_TRUE(ohbp_i2c_clock_rate_is_exact(25000, 125000000));
    TEST_ASSERT_TRUE(ohbp_i2c_clock_rate_is_exact(1000000, 125000000));
    TEST_ASSERT_FALSE(ohbp_i2c_clock_rate_is_exact(27000, 125000000));
    TEST_ASSERT_FALSE(ohbp_i2c_clock_rate_is_exact(0, 125000000));

    /* The SDK truncates 125000000 / 374 to 334224. */
    TEST_ASSERT_FALSE(ohbp_i2c_clock_rate_is_exact(334224, 125000000));

    uint8_t request[64];
    make_request(request, 0x21);
    set_u32(&request[10], 334224);
    TEST_ASSERT_EQUAL_UINT8(0x04, validate_i2c(request, 14, 0, 1));
    set_u32(&request[10], 250000);
    TEST_ASSERT_EQUAL_UINT8(0x00, validate_i2c(request, 14, 0, 1));
}

void test_i2c_clock_mismatch_publishes_one_fault_with_execution_status(void)
{
    uint8_t state = 0;
    uint16_t faults = 9;
    TEST_ASSERT_EQUAL_UINT8(
        0x14, ohbp_i2c_clock_failure_status(100000, 100000, &state, &faults));
    TEST_ASSERT_EQUAL_UINT8(0, state);
    TEST_ASSERT_EQUAL_UINT16(10, faults);

    state = 0;
    faults = 9;
    TEST_ASSERT_EQUAL_UINT8(
        0x15, ohbp_i2c_clock_failure_status(100000, 99999, &state, &faults));
    TEST_ASSERT_EQUAL_UINT8(1, state);
    TEST_ASSERT_EQUAL_UINT16(10, faults);
}

void test_i2c_read_direction_probe_rejects_ten_bit_target_before_unsupported(void)
{
    uint8_t request[64];
    make_request(request, 0x20);
    set_u16(&request[4], 0xffff);
    set_u16(&request[6], 0);
    set_u16(&request[8], 0x8450);
    TEST_ASSERT_EQUAL_UINT8(0x01, validate_i2c(request, 10, 1, 0));

    set_u16(&request[8], 0x8050);
    TEST_ASSERT_EQUAL_UINT8(0x05, validate_i2c(request, 10, 1, 0));

    set_u16(&request[6], 1);
    TEST_ASSERT_EQUAL_UINT8(0x05, validate_i2c(request, 10, 1, 0));

    set_u16(&request[6], 0);
    set_u16(&request[8], 0x0050);
    TEST_ASSERT_EQUAL_UINT8(0x04, validate_i2c(request, 10, 0, 0));
}

void test_spi_validation_precedes_channel_state_gates(void)
{
    uint8_t request[64];

    make_request(request, 0x41);
    TEST_ASSERT_EQUAL_UINT8(0x01,
                            validate_spi(request, 13, 1, 0));
    set_u32(&request[10], 0);
    TEST_ASSERT_EQUAL_UINT8(0x05,
                            validate_spi(request, 14, 1, 0));

    make_request(request, 0x40);
    set_u16(&request[4], 1);
    set_u16(&request[8], 0x0002);
    request[10] = 0xff;
    TEST_ASSERT_EQUAL_UINT8(0x01,
                            validate_spi(request, 11, 1, 0));
    TEST_ASSERT_EQUAL_UINT8(0x05,
                            validate_spi(request, 12, 1, 0));

    set_u16(&request[8], 0x0800);
    TEST_ASSERT_EQUAL_UINT8(0x04,
                            validate_spi(request, 12, 1, 0));
    set_u16(&request[8], 0);
    set_u16(&request[4], 246);
    TEST_ASSERT_EQUAL_UINT8(0x06,
                            validate_spi(request, 257, 1, 0));

    set_u16(&request[4], 1);
    request[10] = 0xff;
    TEST_ASSERT_EQUAL_UINT8(0x0a,
                            validate_spi(request, 12, 1, 0));
    TEST_ASSERT_EQUAL_UINT8(0x0b,
                            validate_spi(request, 12, 3, 0));
}

void test_spi_maximum_read_count_is_a_numeric_limit_violation(void)
{
    uint8_t request[64];
    make_request(request, 0x40);
    set_u16(&request[6], 0xffff);
    request[10] = 0xff;

    TEST_ASSERT_EQUAL_UINT8(0x06, validate_spi(request, 11, 0, 1));
    TEST_ASSERT_EQUAL_UINT8(0x06, validate_spi(request, 11, 1, 0));

    set_u16(&request[8], 2);
    TEST_ASSERT_EQUAL_UINT8(0x05, validate_spi(request, 11, 1, 0));
}

void test_spi_clock_and_reset_echo_targets_are_not_validation_errors(void)
{
    uint8_t request[64];

    make_request(request, 0x41);
    set_u32(&request[10], 20000);
    set_u16(&request[8], 0x1234);
    TEST_ASSERT_EQUAL_UINT8(0x00,
                            validate_spi(request, 14, 3, 0));
    TEST_ASSERT_EQUAL_UINT8(0x0a,
                            validate_spi(request, 14, 1, 0));

    make_request(request, 0x42);
    set_u16(&request[8], 0x1234);
    TEST_ASSERT_EQUAL_UINT8(0x00,
                            validate_spi(request, 10, 1, 0));
    TEST_ASSERT_EQUAL_UINT8(0x0a,
                            validate_spi(request, 10, 2, 0));
}
