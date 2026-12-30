// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "app/channel/channel_work.h"

#include <string.h>

#include "config/capabilities.h"
#include "platform/i2c_bus.h"
#include "platform/system.h"
#include "protocol/ohbp_wire.h"
#include "protocol/request_validation.h"

static void set_clock(ohbp_channel_work_t *work,
                      const ohbp_channel_status_t *status)
{
    const uint8_t *request = work->request.data;
    if (!ohbp_channel_work_enter(work, 1, 0, false)) return;
    uint32_t hz = ohbp_read_u32(&request[10]);
    if (ohbp_i2c_bus_set_clock(hz) != hz) {
        uint32_t restored = ohbp_i2c_bus_set_clock(status->clock_hz);
        uint8_t state = status->state;
        uint16_t faults = 0;
        uint8_t result = ohbp_i2c_clock_failure_status(
            status->clock_hz, restored, &state, &faults);
        work->set_state = state != status->state;
        work->state = state;
        work->faults_add = faults;
        ohbp_channel_work_respond_status(work, result);
        return;
    }
    uint8_t payload[4];
    ohbp_write_u32(payload, hz);
    work->set_clock = true;
    work->clock_hz = hz;
    work->set_state = true;
    work->state = 0u;
    ohbp_channel_work_respond(work, OHBP_STATUS_OK, 0, 0, payload,
                              sizeof(payload));
}

static void reset_channel(ohbp_channel_work_t *work,
                          const ohbp_channel_status_t *status)
{
    if (!ohbp_channel_work_enter(work, 1, 0, true)) return;
    ohbp_i2c_bus_init(status->clock_hz);
    work->set_state = true;
    work->state = status->clock_set ? 0u : 3u;
    work->clear_reset_safe = true;
    ohbp_channel_work_respond_status(work, OHBP_STATUS_OK);
}

static void probe(ohbp_channel_work_t *work, uint8_t target, uint64_t cutoff,
                  const ohbp_channel_status_t *status)
{
    if (!ohbp_channel_work_enter(work, 0, 0, false)) return;
    i2c_probe_result_t result =
        ohbp_i2c_bus_write_probe(target, cutoff, status->clock_hz);
    if (result.started) ohbp_channel_work_count_transaction(work);
    if (result.status >= 0x10u) work->faults_add = 1;
    ohbp_channel_work_respond_status(work, result.status);
}

static void transfer(ohbp_channel_work_t *work, uint8_t target,
                     uint16_t write_count, uint16_t read_count, uint64_t cutoff)
{
    if (!ohbp_channel_work_enter(work, 0, 1, false)) return;
    uint8_t rx[OHBP_I2C_MAX_READ];
    ohbp_i2c_transfer_result_t result = ohbp_i2c_bus_transfer(
        target, &work->request.data[10], write_count, rx, read_count, cutoff);
    if (result.status != OHBP_STATUS_OK) work->faults_add = 1;
    // Statuses 0x10 to 0x14 leave the bus released, so only INTERNAL inhibits.
    if (result.status == OHBP_STATUS_INTERNAL) {
        work->set_state = true;
        work->state = 1u;
    }
    if (result.write_count != 0xffffu) work->tx_add = result.write_count;
    work->rx_add = result.read_count;
    ohbp_channel_work_respond(work, result.status, result.write_count,
                              result.read_count, rx, result.read_count);
}

void ohbp_i2c_channel_execute(ohbp_channel_work_t *work)
{
    const uint8_t *request = work->request.data;
    uint8_t command = request[2];
    ohbp_channel_status_t status = ohbp_channel_work_snapshot(work);
    uint8_t validation = ohbp_validate_i2c_request(
        request, work->request.length, status.state, status.clock_set,
        ohbp_i2c_bus_source_hz(), status.reset_safe);
    if (validation != OHBP_STATUS_OK) {
        ohbp_channel_work_respond_status(work, validation);
        return;
    }
    uint64_t cutoff = ohbp_channel_work_cutoff(work, OHBP_I2C_OPERATION_MS,
                                               OHBP_I2C_CUTOFF_RESERVE_US);
    if (ohbp_system_time_us() >= cutoff) {
        ohbp_channel_work_respond_status(work, OHBP_STATUS_RESOURCE_BUSY);
        return;
    }

    if (command == 0x21u) {
        set_clock(work, &status);
        return;
    }
    if (command == 0x22u) {
        reset_channel(work, &status);
        return;
    }
    uint8_t target = (uint8_t)ohbp_read_u16(&request[8]);
    uint16_t write_count = ohbp_read_u16(&request[4]);
    uint16_t read_count = ohbp_read_u16(&request[6]);
    if (write_count == 0u && read_count == 0u) {
        probe(work, target, cutoff, &status);
    } else {
        transfer(work, target, write_count, read_count, cutoff);
    }
}

void ohbp_i2c_channel_build_info(const ohbp_channel_status_t *status,
                                 uint16_t session_id, uint8_t report[63])
{
    memset(report, 0, 63);
    report[0] = status->state;
    report[1] = 0x06; /* write-read and write-direction probe */
    report[2] = 1;
    ohbp_write_u16(&report[3], session_id);
    ohbp_write_u16(&report[5], OHBP_MAX_MESSAGE);
    ohbp_write_u32(&report[7], status->clock_hz);
    ohbp_write_u16(&report[11], OHBP_I2C_MAX_WRITE);
    ohbp_write_u16(&report[13], OHBP_I2C_MAX_READ);
    ohbp_write_u16(&report[15], 0);
    ohbp_write_u16(&report[17], OHBP_I2C_OPERATION_MS);
    ohbp_write_u16(&report[19], status->controls);
    ohbp_write_u16(&report[21], status->faults);
    ohbp_write_u32(&report[23], status->transactions);
    ohbp_write_u32(&report[27], status->tx_bytes);
    ohbp_write_u32(&report[31], status->rx_bytes);
    ohbp_write_u16(&report[35], status->discards);
}
