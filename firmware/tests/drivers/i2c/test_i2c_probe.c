// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "unity.h"
#include "i2c_probe.h"

#include <stddef.h>

typedef struct {
    bool sda_low;
    bool scl_low;
    bool nack;
    bool busy;
    bool stretch;
    bool stop_stuck;
    bool sda_cannot_drive;
    bool scl_cannot_drive;
    bool expire_on_rise;
    unsigned arbitration_rise;
    unsigned rises;
    unsigned starts;
    unsigned stops;
    unsigned ticks;
    unsigned limit;
    unsigned stretch_until;
    unsigned bits;
} fake_bus_t;

static void sda_low(void *context, bool low)
{
    fake_bus_t *bus = context;
    if (!bus->scl_low && !bus->sda_low && low) bus->starts++;
    if (!bus->scl_low && bus->sda_low && !low) bus->stops++;
    bus->sda_low = low;
}

static void scl_low(void *context, bool low)
{
    fake_bus_t *bus = context;
    if (bus->scl_low && !low) {
        bus->rises++;
        if (bus->rises <= 8) {
            bus->bits = (bus->bits << 1) | !bus->sda_low;
        }
    }
    bus->scl_low = low;
}

static bool sda_high(void *context)
{
    fake_bus_t *bus = context;
    if (bus->sda_cannot_drive) return true;
    if (bus->busy || bus->sda_low) return false;
    if (bus->arbitration_rise == bus->rises && bus->rises != 0 &&
        !bus->scl_low) return false;
    if (bus->rises == 9 && !bus->scl_low && !bus->nack) return false;
    if (bus->stop_stuck && bus->rises >= 10) return false;
    return true;
}

static bool scl_high(void *context)
{
    fake_bus_t *bus = context;
    if (bus->scl_cannot_drive) return true;
    return !bus->scl_low &&
           !(bus->stretch && bus->rises >= 1) &&
           !(bus->stretch_until > bus->ticks && bus->rises >= 1);
}

static bool expired(void *context)
{
    fake_bus_t *bus = context;
    return ++bus->ticks >= bus->limit || (bus->expire_on_rise && bus->rises);
}

static bool cleanup_expired(void *context)
{
    fake_bus_t *bus = context;
    return ++bus->ticks >= bus->limit + 20;
}

static void half_period(void *context)
{
    (void)context;
}

static i2c_probe_result_t run(fake_bus_t *bus)
{
    i2c_probe_io_t io = {
        bus, sda_low, scl_low, sda_high, scl_high, expired, cleanup_expired,
        half_period,
    };
    if (bus->limit == 0) bus->limit = 100;
    return i2c_probe_write(&io, 0x50);
}

void test_i2c_probe_write_sends_address_and_stops_after_ack_or_nack(void)
{
    fake_bus_t ack = {0};
    i2c_probe_result_t result = run(&ack);
    TEST_ASSERT_EQUAL_UINT8(0, result.status);
    TEST_ASSERT_TRUE(result.started);
    TEST_ASSERT_EQUAL_UINT8(0xa0, ack.bits);
    TEST_ASSERT_EQUAL_UINT(10, ack.rises);
    TEST_ASSERT_EQUAL_UINT(1, ack.starts);
    TEST_ASSERT_EQUAL_UINT(1, ack.stops);
    TEST_ASSERT_FALSE(ack.sda_low);
    TEST_ASSERT_FALSE(ack.scl_low);

    fake_bus_t nack = {.nack = true};
    result = run(&nack);
    TEST_ASSERT_EQUAL_UINT8(0x10, result.status);
    TEST_ASSERT_TRUE(result.started);
    TEST_ASSERT_EQUAL_UINT8(0xa0, nack.bits);
    TEST_ASSERT_EQUAL_UINT(10, nack.rises);
    TEST_ASSERT_EQUAL_UINT(1, nack.starts);
    TEST_ASSERT_EQUAL_UINT(1, nack.stops);
    TEST_ASSERT_FALSE(nack.sda_low);
    TEST_ASSERT_FALSE(nack.scl_low);
}

void test_i2c_probe_write_reports_busy_and_stretch_timeout(void)
{
    fake_bus_t busy = {.busy = true};
    i2c_probe_result_t result = run(&busy);
    TEST_ASSERT_EQUAL_UINT8(0x07, result.status);
    TEST_ASSERT_FALSE(result.started);
    TEST_ASSERT_EQUAL_UINT(0, busy.starts);
    TEST_ASSERT_EQUAL_UINT(0, busy.rises);
    TEST_ASSERT_FALSE(busy.sda_low);
    TEST_ASSERT_FALSE(busy.scl_low);

    fake_bus_t stretched = {.stretch = true};
    result = run(&stretched);
    TEST_ASSERT_EQUAL_UINT8(0x13, result.status);
    TEST_ASSERT_TRUE(result.started);
    TEST_ASSERT_EQUAL_UINT(2, stretched.rises);
    TEST_ASSERT_FALSE(stretched.sda_low);
    TEST_ASSERT_FALSE(stretched.scl_low);

    fake_bus_t transient_stretch = {.stretch_until = 20};
    result = run(&transient_stretch);
    TEST_ASSERT_EQUAL_UINT8(0, result.status);
    TEST_ASSERT_TRUE(result.started);
    TEST_ASSERT_EQUAL_UINT8(0xa0, transient_stretch.bits);
    TEST_ASSERT_EQUAL_UINT(10, transient_stretch.rises);
    TEST_ASSERT_EQUAL_UINT(1, transient_stretch.starts);
    TEST_ASSERT_EQUAL_UINT(1, transient_stretch.stops);
    TEST_ASSERT_FALSE(transient_stretch.sda_low);
    TEST_ASSERT_FALSE(transient_stretch.scl_low);
}

void test_i2c_probe_attempts_stop_after_cutoff_but_not_after_arbitration_loss(void)
{
    fake_bus_t interrupted = {.limit = 4};
    i2c_probe_result_t result = run(&interrupted);
    TEST_ASSERT_EQUAL_UINT8(0x13, result.status);
    TEST_ASSERT_TRUE(result.started);
    TEST_ASSERT_EQUAL_UINT(1, interrupted.stops);
    TEST_ASSERT_FALSE(interrupted.sda_low);
    TEST_ASSERT_FALSE(interrupted.scl_low);

    fake_bus_t arbitration = {.arbitration_rise = 1};
    result = run(&arbitration);
    TEST_ASSERT_EQUAL_UINT8(0x12, result.status);
    TEST_ASSERT_EQUAL_UINT(0, arbitration.stops);
    TEST_ASSERT_EQUAL_UINT(1, arbitration.rises);

    fake_bus_t simultaneous = {.arbitration_rise = 1, .expire_on_rise = true};
    result = run(&simultaneous);
    TEST_ASSERT_EQUAL_UINT8(0x12, result.status);
    TEST_ASSERT_EQUAL_UINT(0, simultaneous.stops);
    TEST_ASSERT_EQUAL_UINT(1, simultaneous.rises);
}

void test_i2c_probe_write_releases_both_lines_at_every_cutoff(void)
{
    for (unsigned cutoff = 1; cutoff <= 60; cutoff++) {
        fake_bus_t interrupted = {.limit = cutoff};
        i2c_probe_result_t result = run(&interrupted);
        TEST_ASSERT_TRUE(result.status == 0 || result.status == 0x07 ||
                         result.status == 0x13);
        TEST_ASSERT_FALSE(interrupted.sda_low);
        TEST_ASSERT_FALSE(interrupted.scl_low);
    }
}

void test_i2c_probe_write_reports_arbitration_and_stop_faults(void)
{
    fake_bus_t arbitration = {.arbitration_rise = 1};
    i2c_probe_result_t result = run(&arbitration);
    TEST_ASSERT_EQUAL_UINT8(0x12, result.status);
    TEST_ASSERT_TRUE(result.started);
    TEST_ASSERT_EQUAL_UINT(1, arbitration.rises);
    TEST_ASSERT_FALSE(arbitration.sda_low);
    TEST_ASSERT_FALSE(arbitration.scl_low);

    fake_bus_t stuck_stop = {.stop_stuck = true};
    result = run(&stuck_stop);
    TEST_ASSERT_EQUAL_UINT8(0x14, result.status);
    TEST_ASSERT_TRUE(result.started);
    TEST_ASSERT_FALSE(stuck_stop.sda_low);
    TEST_ASSERT_FALSE(stuck_stop.scl_low);

    fake_bus_t nack_stuck_stop = {.nack = true, .stop_stuck = true};
    result = run(&nack_stuck_stop);
    TEST_ASSERT_EQUAL_UINT8(0x10, result.status);
    TEST_ASSERT_TRUE(result.started);
    TEST_ASSERT_FALSE(nack_stuck_stop.sda_low);
    TEST_ASSERT_FALSE(nack_stuck_stop.scl_low);

}

void test_i2c_probe_write_reports_line_drive_faults(void)
{
    fake_bus_t sda_fault = {.sda_cannot_drive = true};
    i2c_probe_result_t result = run(&sda_fault);
    TEST_ASSERT_EQUAL_UINT8(0x14, result.status);
    TEST_ASSERT_FALSE(result.started);
    TEST_ASSERT_FALSE(sda_fault.sda_low);
    TEST_ASSERT_FALSE(sda_fault.scl_low);

    fake_bus_t scl_fault = {.scl_cannot_drive = true};
    result = run(&scl_fault);
    TEST_ASSERT_EQUAL_UINT8(0x14, result.status);
    TEST_ASSERT_TRUE(result.started);
    TEST_ASSERT_FALSE(scl_fault.sda_low);
    TEST_ASSERT_FALSE(scl_fault.scl_low);
}
