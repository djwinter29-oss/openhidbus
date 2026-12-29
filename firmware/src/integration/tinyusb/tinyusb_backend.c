// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "app/usb/usb_backend.h"

#include <string.h>

#include "FreeRTOS.h"
#include "task.h"
#include "hardware/resets.h"
#include "integration/tinyusb/hid_output.h"
#include "tusb.h"

/* TinyUSB backend for the USB abstraction. TinyUSB callbacks run inside
 * tud_task(), which only ohbp_usb_backend_service() calls. */

#define OHBP_USB_DISCONNECT_MS 100u

bool ohbp_usb_backend_start(void)
{
    reset_block(RESETS_RESET_USBCTRL_BITS);
    vTaskDelay(pdMS_TO_TICKS(OHBP_USB_DISCONNECT_MS));
    return tusb_init();
}

void ohbp_usb_backend_service(void)
{
    tud_task();
}

bool ohbp_usb_backend_in_ready(void)
{
    return tud_hid_ready();
}

bool ohbp_usb_backend_submit_in(const uint8_t report[64])
{
    return tud_hid_report(report[0], &report[1], 63);
}

void ohbp_usb_backend_detach(void)
{
    (void)tud_disconnect();
}

uint16_t tud_hid_get_report_cb(uint8_t instance, uint8_t report_id,
                               hid_report_type_t report_type,
                               uint8_t *buffer, uint16_t reqlen)
{
    (void)instance;
    if (report_type != HID_REPORT_TYPE_FEATURE || reqlen < 63) return 0;
    memset(buffer, 0, reqlen);
    return ohbp_usb_owner_get_feature(report_id, buffer) ? 63 : 0;
}

void tud_hid_set_report_cb(uint8_t instance, uint8_t report_id,
                           hid_report_type_t report_type,
                           uint8_t const *buffer, uint16_t bufsize)
{
    (void)instance;
    if (report_type == HID_REPORT_TYPE_OUTPUT) {
        uint8_t report[64] = {0};
        if (decode_hid_output(report_id, buffer, bufsize, report)) {
            ohbp_usb_owner_output(report);
        } else {
            ohbp_usb_owner_output_discarded(
                report_id ? report_id : (bufsize ? buffer[0] : 0));
        }
        return;
    }
    /* TinyUSB calls this after the control status stage completes. */
    if (report_type == HID_REPORT_TYPE_FEATURE) {
        ohbp_usb_owner_set_feature(report_id, buffer, bufsize);
    }
}

void tud_hid_report_complete_cb(uint8_t instance, uint8_t const *report, uint16_t len)
{
    (void)instance;
    (void)report;
    (void)len;
}

void tud_mount_cb(void)
{
    ohbp_usb_owner_event(OHBP_USB_EVENT_MOUNTED);
}

void tud_umount_cb(void)
{
    ohbp_usb_owner_event(OHBP_USB_EVENT_UNMOUNTED);
}

void tud_suspend_cb(bool remote_wakeup_en)
{
    (void)remote_wakeup_en;
    ohbp_usb_owner_event(OHBP_USB_EVENT_SUSPENDED);
}

void tud_resume_cb(void)
{
    ohbp_usb_owner_event(OHBP_USB_EVENT_RESUMED);
}
