// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "tusb.h"

#include "pico/unique_id.h"
#include "config/capabilities.h"
#include <string.h>

#define USB_VID 0x2E8A
#define USB_PID 0x0000
#define USB_BCD 0x0200
#define ITF_NUM_HID 0
#define ITF_NUM_TOTAL 1
#define STRID_LANGID 0
#define STRID_MANUFACTURER 1
#define STRID_PRODUCT 2
#define STRID_SERIAL 3
#define STRID_HID 4

_Static_assert(OHBP_I2C_CHANNEL_COUNT == 1u && OHBP_SPI_CHANNEL_COUNT == 1u,
               "The HID report descriptor declares one I2C and one SPI channel");

static const uint8_t hid_report_descriptor[] = {
    0x06, 0x4f, 0xff, 0x0a, 0x42, 0x48, 0xa1, 0x01,
    0x15, 0x00, 0x26, 0xff, 0x00, 0x75, 0x08,
    0x85, 0x01, 0x09, 0x04, 0x95, 0x3f, 0xb1, 0x02,
    0x85, 0x02, 0x09, 0x07, 0x95, 0x3f, 0xb1, 0x02,
    0x85, 0x20, 0x09, 0x05, 0x95, 0x3f, 0xb1, 0x02,
    0x85, 0x21, 0x09, 0x02, 0x95, 0x3f, 0x91, 0x02,
    0x09, 0x03, 0x95, 0x3f, 0x81, 0x02,
    0x85, 0x40, 0x09, 0x06, 0x95, 0x3f, 0xb1, 0x02,
    0x85, 0x41, 0x09, 0x02, 0x95, 0x3f, 0x91, 0x02,
    0x09, 0x03, 0x95, 0x3f, 0x81, 0x02,
    0xc0
};

static const tusb_desc_device_t desc_device = {
    .bLength = sizeof(tusb_desc_device_t),
    .bDescriptorType = TUSB_DESC_DEVICE,
    .bcdUSB = USB_BCD,
    .bDeviceClass = TUSB_CLASS_MISC,
    .bDeviceSubClass = MISC_SUBCLASS_COMMON,
    .bDeviceProtocol = MISC_PROTOCOL_IAD,
    .bMaxPacketSize0 = CFG_TUD_ENDPOINT0_SIZE,
    .idVendor = USB_VID,
    .idProduct = USB_PID,
    .bcdDevice = 0x0100,
    .iManufacturer = STRID_MANUFACTURER,
    .iProduct = STRID_PRODUCT,
    .iSerialNumber = STRID_SERIAL,
    .bNumConfigurations = 1,
};

#define EPNUM_HID_OUT 0x01
#define EPNUM_HID_IN  0x81
#define CONFIG_TOTAL_LEN (TUD_CONFIG_DESC_LEN + TUD_HID_INOUT_DESC_LEN)

static const uint8_t desc_configuration[] = {
    TUD_CONFIG_DESCRIPTOR(1, ITF_NUM_TOTAL, 0, CONFIG_TOTAL_LEN,
                          TUSB_DESC_CONFIG_ATT_REMOTE_WAKEUP, 100),
    TUD_HID_INOUT_DESCRIPTOR(ITF_NUM_HID, STRID_HID, HID_ITF_PROTOCOL_NONE,
                             sizeof(hid_report_descriptor), EPNUM_HID_OUT,
                             EPNUM_HID_IN, CFG_TUD_HID_EP_BUFSIZE, 1)
};

static char const *const string_desc_arr[] = {
    (const char[]) {0x09, 0x04},
    "djwinter29-oss",
    OHBP_USB_PRODUCT_NAME,
    NULL,
    OHBP_USB_PRODUCT_NAME,
};

static uint16_t desc_str[33];

uint8_t const *tud_descriptor_device_cb(void)
{
    return (uint8_t const *)&desc_device;
}

uint8_t const *tud_descriptor_configuration_cb(uint8_t index)
{
    (void)index;
    return desc_configuration;
}

uint8_t const *tud_hid_descriptor_report_cb(uint8_t instance)
{
    (void)instance;
    return hid_report_descriptor;
}

uint16_t const *tud_descriptor_string_cb(uint8_t index, uint16_t langid)
{
    (void)langid;

    uint8_t chr_count = 0;
    if (index == STRID_LANGID) {
        memcpy(&desc_str[1], string_desc_arr[0], 2);
        chr_count = 1;
    } else if (index == STRID_SERIAL) {
        char serial[2 * PICO_UNIQUE_BOARD_ID_SIZE_BYTES + 1];
        pico_get_unique_board_id_string(serial, sizeof(serial));
        chr_count = (uint8_t)strlen(serial);
        if (chr_count > 32) chr_count = 32;
        for (uint8_t i = 0; i < chr_count; ++i) desc_str[1 + i] = (uint16_t)serial[i];
    } else {
        if (index >= sizeof(string_desc_arr) / sizeof(string_desc_arr[0]) ||
            string_desc_arr[index] == NULL) {
            return NULL;
        }
        chr_count = (uint8_t)strlen(string_desc_arr[index]);
        if (chr_count > 32) chr_count = 32;
        for (uint8_t i = 0; i < chr_count; ++i) desc_str[1 + i] = (uint16_t)string_desc_arr[index][i];
    }

    desc_str[0] = (uint16_t)((TUSB_DESC_STRING << 8) | (2 * chr_count + 2));
    return desc_str;
}
