// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "../src/i2c_probe.h"

#ifdef NDEBUG
#undef NDEBUG
#endif
#include <assert.h>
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
    return ++bus->ticks >= bus->limit;
}

static void half_period(void *context)
{
    (void)context;
}

static i2c_probe_result_t run(fake_bus_t *bus)
{
    i2c_probe_io_t io = {
        bus, sda_low, scl_low, sda_high, scl_high, expired, half_period,
    };
    if (bus->limit == 0) bus->limit = 100;
    return i2c_probe_write(&io, 0x50);
}

int main(void)
{
    fake_bus_t ack = {0};
    i2c_probe_result_t result = run(&ack);
    assert(result.status == 0 && result.started);
    assert(ack.bits == 0xa0 && ack.rises == 10);
    assert(ack.starts == 1 && ack.stops == 1);
    assert(!ack.sda_low && !ack.scl_low);

    fake_bus_t nack = {.nack = true};
    result = run(&nack);
    assert(result.status == 0x10 && result.started);
    assert(nack.bits == 0xa0 && nack.rises == 10);
    assert(nack.starts == 1 && nack.stops == 1);
    assert(!nack.sda_low && !nack.scl_low);

    fake_bus_t busy = {.busy = true};
    result = run(&busy);
    assert(result.status == 0x07 && !result.started);
    assert(busy.starts == 0 && busy.rises == 0);
    assert(!busy.sda_low && !busy.scl_low);

    fake_bus_t stretched = {.stretch = true};
    result = run(&stretched);
    assert(result.status == 0x13 && result.started);
    assert(stretched.rises == 1);
    assert(!stretched.sda_low && !stretched.scl_low);

    fake_bus_t transient_stretch = {.stretch_until = 20};
    result = run(&transient_stretch);
    assert(result.status == 0 && result.started);
    assert(transient_stretch.bits == 0xa0 && transient_stretch.rises == 10);
    assert(transient_stretch.starts == 1 && transient_stretch.stops == 1);
    assert(!transient_stretch.sda_low && !transient_stretch.scl_low);

    for (unsigned cutoff = 1; cutoff <= 60; cutoff++) {
        fake_bus_t interrupted = {.limit = cutoff};
        result = run(&interrupted);
        assert(result.status == 0 || result.status == 0x07 || result.status == 0x13);
        assert(!interrupted.sda_low && !interrupted.scl_low);
    }

    fake_bus_t arbitration = {.arbitration_rise = 1};
    result = run(&arbitration);
    assert(result.status == 0x12 && result.started);
    assert(arbitration.rises == 1);
    assert(!arbitration.sda_low && !arbitration.scl_low);

    fake_bus_t stuck_stop = {.stop_stuck = true};
    result = run(&stuck_stop);
    assert(result.status == 0x14 && result.started);
    assert(!stuck_stop.sda_low && !stuck_stop.scl_low);

    fake_bus_t nack_stuck_stop = {.nack = true, .stop_stuck = true};
    result = run(&nack_stuck_stop);
    assert(result.status == 0x10 && result.started);
    assert(!nack_stuck_stop.sda_low && !nack_stuck_stop.scl_low);

    fake_bus_t sda_fault = {.sda_cannot_drive = true};
    result = run(&sda_fault);
    assert(result.status == 0x14 && !result.started);
    assert(!sda_fault.sda_low && !sda_fault.scl_low);

    fake_bus_t scl_fault = {.scl_cannot_drive = true};
    result = run(&scl_fault);
    assert(result.status == 0x14 && result.started);
    assert(!scl_fault.sda_low && !scl_fault.scl_low);
    return 0;
}
