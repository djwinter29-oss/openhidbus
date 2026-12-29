// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "unity.h"
#include "session_id.h"

void test_stored_session_id_advances_and_skips_zero(void)
{
    TEST_ASSERT_EQUAL_UINT16(8, ohbp_session_id_next(ohbp_session_id_store_value(7), 0x1234));
    TEST_ASSERT_EQUAL_UINT16(1, ohbp_session_id_next(ohbp_session_id_store_value(0xffff), 0x1234));
}

void test_untrusted_store_uses_nonzero_seed(void)
{
    TEST_ASSERT_EQUAL_UINT16(0x1234, ohbp_session_id_next(0, 0x1234));
    TEST_ASSERT_EQUAL_UINT16(0x1234, ohbp_session_id_next(0x12340007u, 0x1234));
    TEST_ASSERT_EQUAL_UINT16(0x1234, ohbp_session_id_next(OHBP_SESSION_ID_MARKER, 0x1234));
    TEST_ASSERT_EQUAL_UINT16(1, ohbp_session_id_next(0, 0x56785678u));
}
