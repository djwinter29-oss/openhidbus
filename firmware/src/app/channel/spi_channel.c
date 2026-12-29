// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "app/channel/channel_work.h"

#include <string.h>

#include "config/capabilities.h"
#include "drivers/spi/spi_transfer.h"
#include "platform/spi_bus.h"
#include "platform/system.h"
#include "protocol/ohbp_wire.h"
#include "protocol/request_validation.h"

/* Highest controller rate at or below the advertised ceiling. */
static uint32_t spi_max_hz;
static uint8_t spi_tx[OHBP_SPI_MAX_EXCHANGE];
static uint8_t spi_rx[OHBP_SPI_MAX_EXCHANGE];

bool ohbp_spi_channel_init(void)
{
    if (ohbp_spi_bus_selected_clock(OHBP_SPI_MIN_CLOCK_HZ) != OHBP_SPI_MIN_CLOCK_HZ ||
        ohbp_spi_bus_selected_clock(OHBP_SPI_DEFAULT_CLOCK_HZ) !=
            OHBP_SPI_DEFAULT_CLOCK_HZ) {
        return false;
    }
    spi_max_hz = ohbp_spi_bus_selected_clock(OHBP_SPI_CLOCK_CEILING_HZ);
    return true;
}

static void set_clock(ohbp_channel_work_t *work)
{
    if (!ohbp_channel_work_enter(work, 1, 0, false)) return;
    uint32_t requested_hz = ohbp_read_u32(&work->request.data[10]);
    if (requested_hz > spi_max_hz) requested_hz = spi_max_hz;
    uint32_t selected_hz = ohbp_spi_bus_set_clock(requested_hz);
    uint8_t payload[4];
    ohbp_write_u32(payload, selected_hz);
    work->set_clock = true;
    work->clock_hz = selected_hz;
    work->set_state = true;
    work->state = 0u;
    ohbp_channel_work_respond(work, OHBP_STATUS_OK, 0, 0, payload,
                              sizeof(payload));
}

static void reset_channel(ohbp_channel_work_t *work,
                          const ohbp_channel_status_t *status)
{
    if (!ohbp_channel_work_enter(work, 1, 0, true)) return;
    ohbp_spi_bus_init(status->clock_hz);
    work->set_state = true;
    work->state = status->clock_set ? 0u : 3u;
    work->clear_reset_safe = true;
    ohbp_channel_work_respond_status(work, OHBP_STATUS_OK);
}

static void set_config(ohbp_channel_work_t *work)
{
    if (!ohbp_channel_work_enter(work, 1, 0, false)) return;
    ohbp_channel_work_respond(work, OHBP_STATUS_OK, 0, 0,
                              &work->request.data[10], 5);
}

static void exchange(ohbp_channel_work_t *work)
{
    const uint8_t *request = work->request.data;
    uint16_t target = ohbp_read_u16(&request[8]);
    uint16_t write_count = ohbp_read_u16(&request[4]);
    uint16_t read_count = ohbp_read_u16(&request[6]);
    bool half_duplex = (target & 0x1000u) != 0;
    uint16_t clock_count = write_count && read_count && half_duplex
                               ? (uint16_t)(write_count + read_count)
                               : (write_count > read_count ? write_count : read_count);
    memset(spi_tx, request[10], sizeof(spi_tx));
    memcpy(spi_tx, &request[11], write_count);
    uint8_t mode = (uint8_t)((target >> 8) & 0x03u);
    uint8_t select = (uint8_t)(target & 0xffu);

    if (!ohbp_channel_work_enter(work, 0, 1, false)) return;
    int transferred = ohbp_spi_bus_exchange(select, mode, spi_tx, spi_rx,
                                            clock_count);

    ohbp_spi_transfer_result_t result = ohbp_spi_transfer_result(
        transferred, clock_count, write_count, read_count, half_duplex);
    if (result.status != OHBP_STATUS_OK) {
        work->faults_add = 1;
        work->set_state = true;
        work->state = 1u;
        ohbp_channel_work_respond(work, result.status, result.write_count,
                                  result.read_count, NULL, 0);
        return;
    }
    work->tx_add = result.write_count;
    work->rx_add = result.read_count;
    ohbp_channel_work_respond(
        work, OHBP_STATUS_OK, result.write_count, result.read_count,
        result.read_count ? &spi_rx[result.read_offset] : NULL,
        result.read_count);
}

void ohbp_spi_channel_execute(ohbp_channel_work_t *work)
{
    const uint8_t *request = work->request.data;
    uint8_t command = request[2];
    ohbp_channel_status_t status = ohbp_channel_work_snapshot(work);
    uint8_t validation = ohbp_validate_spi_request(
        request, work->request.length, status.state, status.clock_set,
        status.reset_safe);
    if (validation != OHBP_STATUS_OK) {
        ohbp_channel_work_respond_status(work, validation);
        return;
    }
    if (ohbp_system_time_us() >=
        ohbp_channel_work_cutoff(work, OHBP_SPI_OPERATION_MS,
                                 OHBP_SPI_CUTOFF_RESERVE_US)) {
        ohbp_channel_work_respond_status(work, OHBP_STATUS_RESOURCE_BUSY);
        return;
    }

    if (command == 0x41u) {
        set_clock(work);
    } else if (command == 0x42u) {
        reset_channel(work, &status);
    } else if (command == 0x43u) {
        set_config(work);
    } else {
        exchange(work);
    }
}

void ohbp_spi_channel_build_info(const ohbp_channel_status_t *status,
                                 uint16_t session_id, uint8_t report[63])
{
    memset(report, 0, 63);
    report[0] = status->state;
    report[1] = 0xf0; /* Modes 0-3, MSB first. */
    ohbp_write_u16(&report[3], session_id);
    ohbp_write_u16(&report[5], OHBP_MAX_MESSAGE);
    ohbp_write_u32(&report[7], status->clock_hz);
    ohbp_write_u32(&report[11], OHBP_SPI_MIN_CLOCK_HZ);
    ohbp_write_u32(&report[15], spi_max_hz);
    ohbp_write_u16(&report[19], OHBP_SPI_MAX_WRITE);
    ohbp_write_u16(&report[21], OHBP_SPI_MAX_READ);
    ohbp_write_u16(&report[23], OHBP_SPI_MAX_EXCHANGE);
    ohbp_write_u16(&report[25], OHBP_SPI_OPERATION_MS);
    report[27] = OHBP_SPI_CS_COUNT;
    report[28] = 0; /* Both selects are fixed active-low. */
    report[29] = 0;
    report[30] = 0xff; /* Word delay is unsupported. */
    ohbp_write_u16(&report[31], 0);
    ohbp_write_u16(&report[33], status->controls);
    ohbp_write_u32(&report[35], status->transactions);
    ohbp_write_u32(&report[39], status->tx_bytes);
    ohbp_write_u32(&report[43], status->rx_bytes);
    ohbp_write_u16(&report[47], status->faults);
    ohbp_write_u16(&report[49], status->discards);
}
