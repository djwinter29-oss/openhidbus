// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#ifndef TUSB_CONFIG_H_
#define TUSB_CONFIG_H_

#include "pico.h"
#include "tusb_option.h"

#ifndef CFG_TUSB_MCU
/* RP2040 and RP2350 use the RP2040-compatible TinyUSB device controller. */
#define CFG_TUSB_MCU OPT_MCU_RP2040
#endif

#define CFG_TUSB_RHPORT0_MODE (OPT_MODE_DEVICE | OPT_MODE_FULL_SPEED)
#define CFG_TUD_ENABLED 1
#define CFG_TUD_ENDPOINT0_SIZE 64
#define CFG_TUD_HID 1
#define CFG_TUD_HID_EP_BUFSIZE 64

#endif
