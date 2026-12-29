// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "unity.h"
#include "hid_output.h"

#include <string.h>

void test_decode_hid_output_accepts_reports_with_and_without_report_id(void)
{
    uint8_t raw[64] = {0x21, 0x03, 0x00, 0x0a, 0x01, 0x00, 0x20};
    uint8_t decoded[64] = {0};

    TEST_ASSERT_TRUE(decode_hid_output(0, raw, sizeof(raw), decoded));
    TEST_ASSERT_EQUAL_MEMORY(raw, decoded, sizeof(raw));

    memset(decoded, 0, sizeof(decoded));
    TEST_ASSERT_TRUE(decode_hid_output(raw[0], &raw[1], sizeof(raw) - 1, decoded));
    TEST_ASSERT_EQUAL_MEMORY(raw, decoded, sizeof(raw));
}

void test_decode_hid_output_rejects_invalid_report_lengths(void)
{
    uint8_t raw[64] = {0};
    uint8_t decoded[64] = {0};

    TEST_ASSERT_FALSE(decode_hid_output(0, raw, 63, decoded));
    TEST_ASSERT_FALSE(decode_hid_output(0, raw, 0, decoded));
    TEST_ASSERT_FALSE(decode_hid_output(0x21, raw, 64, decoded));
    TEST_ASSERT_FALSE(decode_hid_output(0x21, raw, 62, decoded));
}
