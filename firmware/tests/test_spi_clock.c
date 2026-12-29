// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "unity.h"
#include "spi_clock.h"

void test_spi_clock_selects_highest_supported_nominal_rate(void)
{
    ohbp_spi_clock_t clock;
    TEST_ASSERT_TRUE(ohbp_spi_select_clock(125000000u, 20000u, &clock));
    TEST_ASSERT_EQUAL_UINT32(20000u, clock.hz);
    TEST_ASSERT_EQUAL_UINT32(6250u, clock.prescale * clock.postdiv);

    TEST_ASSERT_TRUE(ohbp_spi_select_clock(125000000u, 1000000u, &clock));
    TEST_ASSERT_EQUAL_UINT32(992063u, clock.hz);

    TEST_ASSERT_TRUE(ohbp_spi_select_clock(150000000u, 1000000u, &clock));
    TEST_ASSERT_EQUAL_UINT32(1000000u, clock.hz);
}

void test_spi_clock_rejects_unrepresentable_ceilings(void)
{
    ohbp_spi_clock_t clock;
    TEST_ASSERT_FALSE(ohbp_spi_select_clock(125000000u, 0u, &clock));
    TEST_ASSERT_FALSE(ohbp_spi_select_clock(0u, 20000u, &clock));
    TEST_ASSERT_FALSE(ohbp_spi_select_clock(1u, 1u, &clock));
    TEST_ASSERT_FALSE(ohbp_spi_select_clock(125000000u, 1000u, &clock));
}

void test_spi_clock_matches_all_controller_divisors_at_boundary_ceilings(void)
{
    const uint32_t sources[] = {125000000u, 150000000u};
    const uint32_t ceilings[] = {20000u, 20001u, 35000u, 100000u,
                                 333333u, 992063u, 1000000u};
    for (unsigned i = 0; i < sizeof(sources) / sizeof(sources[0]); ++i) {
        for (unsigned j = 0; j < sizeof(ceilings) / sizeof(ceilings[0]); ++j) {
            uint32_t expected = 0;
            for (uint32_t prescale = 2; prescale <= 254; prescale += 2) {
                for (uint32_t postdiv = 1; postdiv <= 256; ++postdiv) {
                    uint32_t hz = sources[i] / (prescale * postdiv);
                    if (hz <= ceilings[j] && hz > expected) expected = hz;
                }
            }
            ohbp_spi_clock_t clock;
            TEST_ASSERT_TRUE(ohbp_spi_select_clock(sources[i], ceilings[j], &clock));
            TEST_ASSERT_EQUAL_UINT32(expected, clock.hz);
            TEST_ASSERT_EQUAL_UINT32(clock.hz,
                                     sources[i] / (clock.prescale * clock.postdiv));
        }
    }
}
