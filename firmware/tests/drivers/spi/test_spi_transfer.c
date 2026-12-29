// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "unity.h"
#include "spi_transfer.h"

void test_short_exchange_never_reports_an_unknown_read_count(void)
{
    ohbp_spi_transfer_result_t result =
        ohbp_spi_transfer_result(1, 3, 3, 2, false);
    TEST_ASSERT_EQUAL_HEX8(0x15, result.status);
    TEST_ASSERT_EQUAL_HEX16(0xffff, result.write_count);
    TEST_ASSERT_EQUAL_UINT16(0, result.read_count);

    result = ohbp_spi_transfer_result(-1, 2, 0, 2, false);
    TEST_ASSERT_EQUAL_HEX8(0x15, result.status);
    TEST_ASSERT_EQUAL_UINT16(0, result.write_count);
    TEST_ASSERT_EQUAL_UINT16(0, result.read_count);
}

void test_successful_exchange_reports_counts_and_read_position(void)
{
    ohbp_spi_transfer_result_t result =
        ohbp_spi_transfer_result(3, 3, 3, 2, false);
    TEST_ASSERT_EQUAL_HEX8(0, result.status);
    TEST_ASSERT_EQUAL_UINT16(3, result.write_count);
    TEST_ASSERT_EQUAL_UINT16(2, result.read_count);
    TEST_ASSERT_EQUAL_UINT16(0, result.read_offset);

    result = ohbp_spi_transfer_result(5, 5, 3, 2, true);
    TEST_ASSERT_EQUAL_HEX8(0, result.status);
    TEST_ASSERT_EQUAL_UINT16(3, result.read_offset);
}
