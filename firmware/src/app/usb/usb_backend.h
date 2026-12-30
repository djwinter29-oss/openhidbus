// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#ifndef OHBP_USB_BACKEND_H
#define OHBP_USB_BACKEND_H

#include <stdbool.h>
#include <stdint.h>

/*
 * USB abstraction between the OHBP USB owner and a USB stack backend.
 * The backend owns the controller, descriptors and the stack's report-ID
 * convention; the owner owns OHBP policy. Every call in either direction
 * runs in the USB-owner task.
 */

typedef enum {
    OHBP_USB_EVENT_MOUNTED,
    OHBP_USB_EVENT_UNMOUNTED,
    OHBP_USB_EVENT_SUSPENDED,
    OHBP_USB_EVENT_RESUMED,
} ohbp_usb_event_t;

/* Owner to backend. */

/* Hold the controller detached long enough for the host to see a
 * disconnect, then start the stack. Returns false if it cannot start. */
bool ohbp_usb_backend_start(void);
/* Process pending controller events; callbacks below run from here. */
void ohbp_usb_backend_service(void);
/* True when the interrupt IN endpoint can accept a report. */
bool ohbp_usb_backend_in_ready(void);
/* Arm one 64-byte report (report ID first) on the interrupt IN endpoint.
 * True means the endpoint accepted it, not that the host received it. */
bool ohbp_usb_backend_submit_in(const uint8_t report[64]);
/* Detach from the bus before a System Reset restart. */
void ohbp_usb_backend_detach(void);

/* Backend to owner, implemented by the USB owner. */

/* Fill a 63-byte Feature report; return false to stall the request. */
bool ohbp_usb_owner_get_feature(uint8_t report_id, uint8_t report[63]);
/* A Feature SET_REPORT whose control transfer has completed. */
void ohbp_usb_owner_set_feature(uint8_t report_id, const uint8_t *data,
                                uint16_t length);
/* A complete 64-byte Output report (report ID first), in arrival order. */
void ohbp_usb_owner_output(const uint8_t report[64]);
/* An Output report with a wrong size; report_id may be zero if unknown. */
void ohbp_usb_owner_output_discarded(uint8_t report_id);
void ohbp_usb_owner_event(ohbp_usb_event_t event);

#endif
