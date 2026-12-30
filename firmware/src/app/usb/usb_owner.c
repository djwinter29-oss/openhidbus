// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "app/usb/usb_owner.h"

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include "FreeRTOS.h"
#include "task.h"
#include "app/channel/channel_tasks.h"
#include "app/usb/usb_backend.h"
#include "config/capabilities.h"
#include "platform/system.h"
#include "protocol/ohbp_wire.h"
#include "protocol/request_validation.h"
#include "protocol/session_id.h"

#define OHBP_USB_TASK_STACK_SIZE 1024u
#define OHBP_USB_TASK_PRIORITY (tskIDLE_PRIORITY + 2u)
/* After an accepted System Reset: wait this long for channel work to stop,
 * then detach and restart. The watchdog escalation bounds the whole path. */
#define OHBP_REBOOT_CLEANUP_MS 300u
#define OHBP_REBOOT_DETACH_MS 10u
#define OHBP_REBOOT_ESCALATION_MS 500u

_Static_assert(OHBP_REBOOT_CLEANUP_MS + OHBP_REBOOT_DETACH_MS <
                   OHBP_REBOOT_ESCALATION_MS,
               "Reboot escalation must follow cleanup and detach");

static StaticTask_t usb_task_control_block;
static StackType_t usb_task_stack[OHBP_USB_TASK_STACK_SIZE];

/* USB-task-owned accepted-reboot latch. */
static bool rebooting;
static TickType_t reboot_accepted_at;
static bool send_spi_first;

static void start_session(void)
{
    uint16_t id = ohbp_session_id_next(ohbp_system_session_store_read(),
                                       ohbp_system_random32());
    ohbp_system_session_store_write(ohbp_session_id_store_value(id));
    ohbp_channels_session_start(id);
}

static void build_identity(uint8_t report[63])
{
    memset(report, 0, 63);
    memcpy(&report[0], "OHB1", 4);
    report[4] = 1;
    ohbp_write_u16(&report[5], ohbp_channels_session_id());
    memcpy(&report[7], OHBP_BOARD_NAME, sizeof(OHBP_BOARD_NAME) - 1u);
    memcpy(&report[15], OHBP_MCU_NAME, sizeof(OHBP_MCU_NAME) - 1u);
    report[26] = OHBP_I2C_CHANNEL_COUNT;
    report[27] = OHBP_SPI_CHANNEL_COUNT;
}

static bool data_channel(uint8_t report_id, ohbp_channel_id_t *channel)
{
    if (report_id == OHBP_REPORT_I2C_DATA) {
        *channel = OHBP_CHANNEL_I2C;
    } else if (report_id == OHBP_REPORT_SPI_DATA) {
        *channel = OHBP_CHANNEL_SPI;
    } else {
        return false;
    }
    return true;
}

bool ohbp_usb_owner_get_feature(uint8_t report_id, uint8_t report[63])
{
    if (report_id == OHBP_REPORT_IDENTITY) {
        build_identity(report);
    } else if (report_id == OHBP_REPORT_I2C_INFO) {
        ohbp_channels_build_info(OHBP_CHANNEL_I2C, report);
    } else if (report_id == OHBP_REPORT_SPI_INFO) {
        ohbp_channels_build_info(OHBP_CHANNEL_SPI, report);
    } else if (report_id == OHBP_REPORT_RESET) {
        report[0] = rebooting ? 1 : 0;
    } else {
        return false;
    }
    return true;
}

void ohbp_usb_owner_set_feature(uint8_t report_id, const uint8_t *data,
                                uint16_t length)
{
    if (report_id == OHBP_REPORT_RESET &&
        ohbp_should_start_reboot(rebooting, data, length)) {
        rebooting = true;
        reboot_accepted_at = xTaskGetTickCount();
        ohbp_channels_close_for_reboot();
        ohbp_system_restart_after_ms(OHBP_REBOOT_ESCALATION_MS);
    }
}

void ohbp_usb_owner_output(const uint8_t report[64])
{
    ohbp_channel_id_t channel;
    /* Output after an accepted System Reset is dropped without counts. */
    if (rebooting || !data_channel(report[0], &channel)) return;
    ohbp_channels_receive(channel, report);
}

void ohbp_usb_owner_output_discarded(uint8_t report_id)
{
    ohbp_channel_id_t channel;
    if (rebooting || !data_channel(report_id, &channel)) return;
    ohbp_channels_count_discard(channel);
}

void ohbp_usb_owner_event(ohbp_usb_event_t event)
{
    switch (event) {
    case OHBP_USB_EVENT_MOUNTED:
        if (!rebooting) start_session();
        break;
    case OHBP_USB_EVENT_UNMOUNTED:
        if (!rebooting) ohbp_channels_session_start(ohbp_channels_session_id());
        break;
    case OHBP_USB_EVENT_SUSPENDED:
        ohbp_channels_suspend();
        break;
    case OHBP_USB_EVENT_RESUMED:
        ohbp_channels_resume();
        break;
    }
}

static bool send_channel_response(ohbp_channel_id_t channel)
{
    uint8_t frame[64];
    if (!ohbp_channels_next_frame(channel, frame)) return false;
    if (ohbp_usb_backend_submit_in(frame)) {
        ohbp_channels_commit_frame(channel);
        return true;
    }
    /* The backend reported the endpoint ready and then refused the frame. */
    ohbp_channels_restrict(channel);
    return false;
}

static void send_ready_response(void)
{
    if (rebooting || !ohbp_usb_backend_in_ready()) return;
    ohbp_channel_id_t first = send_spi_first ? OHBP_CHANNEL_SPI : OHBP_CHANNEL_I2C;
    ohbp_channel_id_t second = send_spi_first ? OHBP_CHANNEL_I2C : OHBP_CHANNEL_SPI;
    if (!send_channel_response(first) && ohbp_usb_backend_in_ready()) {
        (void)send_channel_response(second);
    }
    send_spi_first = !send_spi_first;
}

static void service_reboot(void)
{
    TickType_t elapsed = xTaskGetTickCount() - reboot_accepted_at;
    if (!ohbp_channels_idle() &&
        elapsed < pdMS_TO_TICKS(OHBP_REBOOT_CLEANUP_MS)) {
        return;
    }
    ohbp_usb_backend_detach();
    ohbp_system_restart_after_ms(OHBP_REBOOT_DETACH_MS);
    for (;;) vTaskDelay(portMAX_DELAY);
}

static void usb_owner_task(void *argument)
{
    (void)argument;
    if (!ohbp_usb_backend_start()) ohbp_system_fatal("Failed to initialize USB");
    TickType_t last_wake = xTaskGetTickCount();
    for (;;) {
        ohbp_usb_backend_service();
        if (rebooting) {
            service_reboot();
        } else {
            send_ready_response();
        }
        vTaskDelayUntil(&last_wake, pdMS_TO_TICKS(1u));
    }
}

void ohbp_usb_owner_start(void)
{
    if (!ohbp_channels_start()) ohbp_system_fatal("Failed to start OpenHIDBus channels");
    start_session();
    TaskHandle_t task = xTaskCreateStatic(
        usb_owner_task, "ohbp_usb", OHBP_USB_TASK_STACK_SIZE, NULL,
        OHBP_USB_TASK_PRIORITY, usb_task_stack, &usb_task_control_block);
    if (task == NULL) ohbp_system_fatal("Failed to create OpenHIDBus USB task");
    vTaskCoreAffinitySet(task, 1u);
}
