// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "app/channel/channel_tasks.h"

#include <string.h>

#include "FreeRTOS.h"
#include "task.h"
#include "app/channel/channel_work.h"
#include "config/capabilities.h"
#include "platform/system.h"
#include "protocol/channel_buffer.h"
#include "protocol/ohbp_wire.h"

#define OHBP_CHANNEL_TASK_STACK_SIZE 512u
#define OHBP_CHANNEL_TASK_PRIORITY (tskIDLE_PRIORITY + 1u)
#define OHBP_CHANNEL_POLL_MS 10u

struct ohbp_channel {
    ohbp_channel_buffer_t buffer;
    ohbp_channel_status_t status;
    /* Old-generation work still owned the controller at a session cutover. */
    bool cutover_pending;
    TaskHandle_t task;
};

typedef struct {
    const char *name;
    uint8_t data_report_id;
    uint32_t default_clock_hz;
    void (*execute)(ohbp_channel_work_t *work);
    void (*build_info)(const ohbp_channel_status_t *status,
                       uint16_t session_id, uint8_t report[63]);
} channel_kind_t;

static const channel_kind_t kinds[OHBP_CHANNEL_COUNT] = {
    [OHBP_CHANNEL_I2C] = {"ohbp_i2c", OHBP_REPORT_I2C_DATA,
                          OHBP_I2C_DEFAULT_CLOCK_HZ, ohbp_i2c_channel_execute,
                          ohbp_i2c_channel_build_info},
    [OHBP_CHANNEL_SPI] = {"ohbp_spi", OHBP_REPORT_SPI_DATA,
                          OHBP_SPI_DEFAULT_CLOCK_HZ, ohbp_spi_channel_execute,
                          ohbp_spi_channel_build_info},
};

static ohbp_channel_t channels[OHBP_CHANNEL_COUNT];
static ohbp_channel_work_t works[OHBP_CHANNEL_COUNT];
static StaticTask_t task_blocks[OHBP_CHANNEL_COUNT];
static StackType_t task_stacks[OHBP_CHANNEL_COUNT][OHBP_CHANNEL_TASK_STACK_SIZE];
static uint16_t session_id;
static bool rebooting;
static bool suspended;
static uint64_t suspend_started_us;

/* Short critical sections order USB admission, execution entry and commit. */
#define LOCK() taskENTER_CRITICAL()
#define UNLOCK() taskEXIT_CRITICAL()

ohbp_channel_status_t ohbp_channel_work_snapshot(const ohbp_channel_work_t *work)
{
    LOCK();
    ohbp_channel_status_t status = work->channel->status;
    UNLOCK();
    return status;
}

void ohbp_channel_work_respond(ohbp_channel_work_t *work, uint8_t status,
                               uint16_t write_count, uint16_t read_count,
                               const uint8_t *payload, uint16_t payload_length)
{
    const uint8_t *request = work->request.data;
    memset(work->response, 0, sizeof(work->response));
    ohbp_write_u16(&work->response[0], ohbp_read_u16(&request[0]));
    work->response[2] = request[2];
    work->response[3] = status;
    ohbp_write_u16(&work->response[4], write_count);
    ohbp_write_u16(&work->response[6], read_count);
    ohbp_write_u16(&work->response[8], ohbp_read_u16(&request[8]));
    if (payload_length) memcpy(&work->response[10], payload, payload_length);
    work->response_length = (uint16_t)(10u + payload_length);
}

void ohbp_channel_work_respond_status(ohbp_channel_work_t *work, uint8_t status)
{
    ohbp_channel_work_respond(work, status, 0, 0, NULL, 0);
}

bool ohbp_channel_work_enter(ohbp_channel_work_t *work, uint16_t controls,
                             uint32_t transactions, bool resetting)
{
    ohbp_channel_t *channel = work->channel;
    LOCK();
    bool open = work->request.generation == channel->buffer.generation &&
                !channel->buffer.transport_restricted && !rebooting;
    if (open) {
        channel->status.controls += controls;
        channel->status.transactions += transactions;
        if (resetting) channel->status.state = 2u;
    }
    UNLOCK();
    return open;
}

void ohbp_channel_work_count_transaction(ohbp_channel_work_t *work)
{
    ohbp_channel_t *channel = work->channel;
    LOCK();
    if (work->request.generation == channel->buffer.generation) {
        channel->status.transactions++;
    }
    UNLOCK();
}

uint64_t ohbp_channel_work_cutoff(const ohbp_channel_work_t *work,
                                  uint32_t operation_ms, uint32_t reserve_us)
{
    return work->request.accepted_us + (uint64_t)operation_ms * 1000u -
           reserve_us;
}

/* Publish the response together with its state, settings and counts. */
static void commit(ohbp_channel_work_t *work)
{
    ohbp_channel_t *channel = work->channel;
    bool unsafe = work->set_state && work->state == 1u;
    LOCK();
    bool same_generation = work->request.generation == channel->buffer.generation;
    if (ohbp_channel_buffer_publish(&channel->buffer, work->request.generation,
                                    work->response, work->response_length)) {
        ohbp_channel_status_t *status = &channel->status;
        if (work->set_state) status->state = work->state;
        if (work->set_clock) {
            status->clock_hz = work->clock_hz;
            status->clock_set = true;
        }
        if (work->clear_reset_safe) status->reset_safe = false;
        status->tx_bytes += work->tx_add;
        status->rx_bytes += work->rx_add;
        status->faults += work->faults_add;
    } else if (same_generation) {
        /* Transport restriction or reboot won: no response-derived counts. */
        if (unsafe) channel->status.state = 1u;
    } else if (channel->cutover_pending) {
        /* Old work finished after cutover: report only its safety outcome. */
        channel->cutover_pending = false;
        channel->status.reset_safe = !unsafe;
        if (unsafe) channel->status.state = 1u;
    }
    UNLOCK();
}

static void channel_task(void *argument)
{
    ohbp_channel_work_t *work = argument;
    ohbp_channel_t *channel = work->channel;
    const channel_kind_t *kind = &kinds[channel - channels];
    for (;;) {
        (void)ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(OHBP_CHANNEL_POLL_MS));
        LOCK();
        bool taken = ohbp_channel_buffer_take(&channel->buffer,
                                              !rebooting && !suspended,
                                              &work->request);
        UNLOCK();
        if (!taken) continue;

        work->response_length = 0;
        work->tx_add = 0;
        work->rx_add = 0;
        work->faults_add = 0;
        work->set_state = false;
        work->set_clock = false;
        work->clear_reset_safe = false;
        if (work->request.duplicate) {
            ohbp_channel_work_respond_status(work, OHBP_STATUS_DUPLICATE);
        } else {
            kind->execute(work);
        }
        commit(work);
    }
}

static void reset_status(ohbp_channel_status_t *status, uint32_t clock_hz)
{
    memset(status, 0, sizeof(*status));
    status->state = 3u;
    status->clock_hz = clock_hz;
}

bool ohbp_channels_start(void)
{
    if (!ohbp_spi_channel_init()) return false;
    for (unsigned i = 0; i < OHBP_CHANNEL_COUNT; ++i) {
        works[i].channel = &channels[i];
        channels[i].task = xTaskCreateStatic(
            channel_task, kinds[i].name, OHBP_CHANNEL_TASK_STACK_SIZE,
            &works[i], OHBP_CHANNEL_TASK_PRIORITY, task_stacks[i],
            &task_blocks[i]);
        if (channels[i].task == NULL) return false;
    }
    return true;
}

void ohbp_channels_session_start(uint16_t id)
{
    LOCK();
    session_id = id;
    for (unsigned i = 0; i < OHBP_CHANNEL_COUNT; ++i) {
        ohbp_channel_t *channel = &channels[i];
        bool old_work = ohbp_channel_buffer_session_reset(&channel->buffer);
        reset_status(&channel->status, kinds[i].default_clock_hz);
        if (old_work) {
            channel->status.state = 1u;
            channel->cutover_pending = true;
        }
    }
    UNLOCK();
}

uint16_t ohbp_channels_session_id(void)
{
    LOCK();
    uint16_t id = session_id;
    UNLOCK();
    return id;
}

void ohbp_channels_receive(ohbp_channel_id_t id, const uint8_t report[64])
{
    ohbp_channel_t *channel = &channels[id];
    uint64_t now_us = ohbp_system_time_us();
    LOCK();
    ohbp_frame_result_t result =
        ohbp_channel_buffer_receive(&channel->buffer, report, now_us);
    if (result == OHBP_FRAME_INVALID_WITH_PARTIAL) {
        channel->status.discards += 2u;
    } else if (result != OHBP_FRAME_PARTIAL && result != OHBP_FRAME_COMPLETE) {
        channel->status.discards++;
    }
    UNLOCK();
    if (result == OHBP_FRAME_COMPLETE) xTaskNotifyGive(channel->task);
}

void ohbp_channels_count_discard(ohbp_channel_id_t id)
{
    LOCK();
    channels[id].status.discards++;
    UNLOCK();
}

bool ohbp_channels_next_frame(ohbp_channel_id_t id, uint8_t frame[64])
{
    LOCK();
    bool ready = ohbp_channel_buffer_response_frame(
        &channels[id].buffer, kinds[id].data_report_id, frame);
    UNLOCK();
    return ready;
}

void ohbp_channels_commit_frame(ohbp_channel_id_t id)
{
    LOCK();
    (void)ohbp_channel_buffer_commit_frame(&channels[id].buffer);
    UNLOCK();
}

void ohbp_channels_restrict(ohbp_channel_id_t id)
{
    LOCK();
    ohbp_channel_buffer_restrict(&channels[id].buffer);
    channels[id].status.state = 1u;
    UNLOCK();
}

void ohbp_channels_build_info(ohbp_channel_id_t id, uint8_t report[63])
{
    LOCK();
    ohbp_channel_status_t status = channels[id].status;
    uint16_t current_session = session_id;
    UNLOCK();
    kinds[id].build_info(&status, current_session, report);
}

void ohbp_channels_close_for_reboot(void)
{
    LOCK();
    rebooting = true;
    UNLOCK();
}

bool ohbp_channels_idle(void)
{
    bool idle = true;
    LOCK();
    for (unsigned i = 0; i < OHBP_CHANNEL_COUNT; ++i) {
        idle = idle && !channels[i].buffer.executing;
    }
    UNLOCK();
    return idle;
}

void ohbp_channels_suspend(void)
{
    uint64_t now_us = ohbp_system_time_us();
    LOCK();
    if (!suspended) {
        suspended = true;
        suspend_started_us = now_us;
    }
    UNLOCK();
}

void ohbp_channels_resume(void)
{
    uint64_t now_us = ohbp_system_time_us();
    LOCK();
    if (suspended) {
        uint64_t suspended_us = now_us - suspend_started_us;
        for (unsigned i = 0; i < OHBP_CHANNEL_COUNT; ++i) {
            ohbp_channel_buffer_exclude_suspend(&channels[i].buffer, suspended_us);
        }
        suspended = false;
    }
    UNLOCK();
    for (unsigned i = 0; i < OHBP_CHANNEL_COUNT; ++i) {
        if (channels[i].task != NULL) xTaskNotifyGive(channels[i].task);
    }
}
