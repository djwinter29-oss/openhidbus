// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "hardware/clocks.h"
#include "hardware/i2c.h"
#include "hardware/resets.h"
#include "hardware/spi.h"
#include "hardware/watchdog.h"
#include "FreeRTOS.h"
#include "pico/stdlib.h"
#include "pico/unique_id.h"
#include "task.h"
#include "tusb.h"
#include "app/usb/channel_buffer.h"
#include "app/usb/hid_output.h"
#include "app/usb/usb_task.h"
#include "config/board.h"
#include "drivers/i2c/i2c_probe.h"
#include "platform/board.h"

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#define OHBP_REPORT_IDENTITY 0x01u
#define OHBP_REPORT_RESET 0x02u
#define OHBP_REPORT_I2C_INFO 0x20u
#define OHBP_REPORT_I2C_DATA 0x21u
#define OHBP_REPORT_SPI_INFO 0x40u
#define OHBP_REPORT_SPI_DATA 0x41u
#define OHBP_OPERATION_MS 100u
#define OHBP_SPI_OPERATION_MS 250u
#define OHBP_SPI_MAX_EXCHANGE 246u
#define OHBP_USB_TASK_STACK_SIZE 1024u
#define OHBP_USB_DISCONNECT_MS 100u

static StaticTask_t usb_task_control_block;
static StackType_t usb_task_stack[OHBP_USB_TASK_STACK_SIZE];

static void usb_owner_task(void *argument);

typedef struct {
    uint8_t state;
    uint16_t session_id;
    uint32_t clock_hz;
    uint16_t controls;
    uint32_t transactions;
    uint32_t tx_bytes;
    uint32_t rx_bytes;
    uint16_t faults;
    uint16_t discards;
} i2c_channel_t;

static i2c_channel_t i2c_channel;
static bool i2c_clock_set;
static uint16_t next_session_id = 1;
static ohbp_channel_buffer_t i2c_buffer;
static uint64_t i2c_request_cutoff;

static bool rebooting;

typedef struct {
    uint8_t state;
    uint16_t session_id;
    uint32_t clock_hz;
    uint16_t controls;
    uint32_t transactions;
    uint32_t tx_bytes;
    uint32_t rx_bytes;
    uint16_t faults;
    uint16_t discards;
} spi_channel_t;

static spi_channel_t spi_channel;
static bool spi_clock_set;
static ohbp_channel_buffer_t spi_buffer;
static uint8_t spi_rx[OHBP_SPI_MAX_EXCHANGE];
static uint8_t spi_tx[OHBP_SPI_MAX_EXCHANGE];
static bool send_spi_first;

static void write_u16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}

static void write_u32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
    p[2] = (uint8_t)(v >> 16);
    p[3] = (uint8_t)(v >> 24);
}

static uint16_t read_u16(const uint8_t *p)
{
    return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}

static uint32_t read_u32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static void clear_channel_session(void)
{
    i2c_channel.state = 3;
    i2c_channel.clock_hz = 100000;
    i2c_channel.controls = 0;
    i2c_channel.transactions = 0;
    i2c_channel.tx_bytes = 0;
    i2c_channel.rx_bytes = 0;
    i2c_channel.faults = 0;
    i2c_channel.discards = 0;
    ohbp_channel_buffer_reset(&i2c_buffer);
    i2c_clock_set = false;
    spi_channel.state = 3;
    spi_channel.session_id = i2c_channel.session_id;
    spi_channel.clock_hz = 100000;
    spi_channel.controls = 0;
    spi_channel.transactions = 0;
    spi_channel.tx_bytes = 0;
    spi_channel.rx_bytes = 0;
    spi_channel.faults = 0;
    spi_channel.discards = 0;
    ohbp_channel_buffer_reset(&spi_buffer);
    spi_clock_set = false;
}

static void build_identity(uint8_t report[64])
{
    memset(report, 0, 63);
    memcpy(&report[0], "OHB1", 4);
    report[4] = 1;
    write_u16(&report[5], i2c_channel.session_id);
    memcpy(&report[7], OHBP_BOARD_NAME, sizeof(OHBP_BOARD_NAME) - 1u);
    memcpy(&report[15], OHBP_MCU_NAME, sizeof(OHBP_MCU_NAME) - 1u);
    report[26] = 1;
    report[27] = 1;
}

static void build_i2c_info(uint8_t report[64])
{
    memset(report, 0, 63);
    report[0] = i2c_channel.state;
    report[1] = 0x06; /* write-read and write-direction probe */
    report[2] = 1;
    write_u16(&report[3], i2c_channel.session_id);
    write_u16(&report[5], OHBP_MAX_MESSAGE);
    write_u32(&report[7], i2c_channel.clock_hz);
    write_u16(&report[11], 54);
    write_u16(&report[13], 54);
    write_u16(&report[15], 0);
    write_u16(&report[17], OHBP_OPERATION_MS);
    write_u16(&report[19], i2c_channel.controls);
    write_u16(&report[21], i2c_channel.faults);
    write_u32(&report[23], i2c_channel.transactions);
    write_u32(&report[27], i2c_channel.tx_bytes);
    write_u32(&report[31], i2c_channel.rx_bytes);
    write_u16(&report[35], i2c_channel.discards);
}

static void build_spi_info(uint8_t report[64])
{
    memset(report, 0, 63);
    report[0] = spi_channel.state;
    report[1] = 0xf0; /* Modes 0–3, MSB first. */
    write_u16(&report[3], spi_channel.session_id);
    write_u16(&report[5], OHBP_MAX_MESSAGE);
    write_u32(&report[7], spi_channel.clock_hz);
    write_u32(&report[11], 20000);
    write_u32(&report[15], 1000000);
    write_u16(&report[19], OHBP_MAX_MESSAGE - 11);
    write_u16(&report[21], OHBP_MAX_MESSAGE - 10);
    write_u16(&report[23], OHBP_SPI_MAX_EXCHANGE);
    write_u16(&report[25], OHBP_SPI_OPERATION_MS);
    report[27] = OHBP_SPI_CS_COUNT;
    report[28] = 0; /* Both selects are fixed active-low. */
    report[29] = 0;
    report[30] = 0xff; /* Word delay is unsupported. */
    write_u16(&report[31], 0);
    write_u16(&report[33], spi_channel.controls);
    write_u32(&report[35], spi_channel.transactions);
    write_u32(&report[39], spi_channel.tx_bytes);
    write_u32(&report[43], spi_channel.rx_bytes);
    write_u16(&report[47], spi_channel.faults);
    write_u16(&report[49], spi_channel.discards);
}

static void prepare_response(const uint8_t *request, uint16_t status,
                             uint16_t write_count, uint16_t read_count,
                             uint16_t target, const uint8_t *payload,
                             uint16_t payload_length)
{
    uint8_t *response = i2c_buffer.response;
    memset(response, 0, OHBP_MAX_MESSAGE);
    i2c_buffer.response_length = 10 + payload_length;
    write_u16(&response[0], read_u16(&request[0]));
    response[2] = request[2];
    response[3] = (uint8_t)status;
    write_u16(&response[4], write_count);
    write_u16(&response[6], read_count);
    write_u16(&response[8], target);
    if (payload_length) memcpy(&response[10], payload, payload_length);
    i2c_buffer.response_sent = 0;
    i2c_buffer.pending_sequence = read_u16(request);
}

static void queue_status(const uint8_t *request, uint8_t status)
{
    prepare_response(request, status, 0, 0, read_u16(&request[8]), NULL, 0);
}

typedef struct {
    uint64_t cutoff;
    uint32_t half_cycles;
} probe_context_t;

static void probe_sda_low(void *context, bool low)
{
    (void)context;
    gpio_set_dir(OHBP_I2C_SDA_PIN, low);
}

static void probe_scl_low(void *context, bool low)
{
    (void)context;
    gpio_set_dir(OHBP_I2C_SCL_PIN, low);
}

static bool probe_sda_high(void *context)
{
    (void)context;
    return gpio_get(OHBP_I2C_SDA_PIN);
}

static bool probe_scl_high(void *context)
{
    (void)context;
    return gpio_get(OHBP_I2C_SCL_PIN);
}

static bool probe_expired(void *context)
{
    probe_context_t *probe = context;
    return time_us_64() >= probe->cutoff;
}

static void probe_half_period(void *context)
{
    probe_context_t *probe = context;
    busy_wait_at_least_cycles(probe->half_cycles);
}

static i2c_probe_result_t execute_write_probe(uint8_t target)
{
    while (i2c_get_hw(i2c0)->status & I2C_IC_STATUS_ACTIVITY_BITS) {
        if (time_us_64() >= i2c_request_cutoff) {
            return (i2c_probe_result_t){0x09, false};
        }
        tight_loop_contents();
    }
    probe_context_t context = {
        i2c_request_cutoff,
        (clock_get_hz(clk_sys) + 2u * i2c_channel.clock_hz - 1u) /
            (2u * i2c_channel.clock_hz),
    };
    const i2c_probe_io_t io = {
        &context, probe_sda_low, probe_scl_low, probe_sda_high,
        probe_scl_high, probe_expired, probe_half_period,
    };

    gpio_put(OHBP_I2C_SDA_PIN, 0);
    gpio_put(OHBP_I2C_SCL_PIN, 0);
    gpio_set_dir(OHBP_I2C_SDA_PIN, GPIO_IN);
    gpio_set_dir(OHBP_I2C_SCL_PIN, GPIO_IN);
    gpio_set_function(OHBP_I2C_SDA_PIN, GPIO_FUNC_SIO);
    gpio_set_function(OHBP_I2C_SCL_PIN, GPIO_FUNC_SIO);
    i2c_probe_result_t result = i2c_probe_write(&io, target);
    gpio_set_function(OHBP_I2C_SDA_PIN, GPIO_FUNC_I2C);
    gpio_set_function(OHBP_I2C_SCL_PIN, GPIO_FUNC_I2C);
    return result;
}

static void execute_i2c_request(const uint8_t *request, uint16_t length)
{
    uint8_t cmd = request[2];
    uint16_t target = read_u16(&request[8]);

    if (cmd != 0x20u && cmd != 0x21u && cmd != 0x22u) {
        queue_status(request, 0x03);
        return;
    }
    if (i2c_channel.state == 3 && cmd != 0x21u && cmd != 0x22u) {
        queue_status(request, 0x0b);
        return;
    }
    if (i2c_channel.state == 1 && cmd != 0x22u) {
        queue_status(request, 0x0au);
        return;
    }
    if (i2c_channel.state == 2) {
        queue_status(request, 0x0au);
        return;
    }

    if (cmd == 0x21u) {
        if (length != 14 || read_u16(&request[4]) != 0 ||
            read_u16(&request[6]) != 0 || target != 0) {
            queue_status(request, 0x01);
            return;
        }
        uint32_t hz = read_u32(&request[10]);
        if (hz < 25000u || hz > 1000000u) {
            queue_status(request, 0x05);
            return;
        }
        i2c_channel.controls++;
        i2c_channel.clock_hz = ohbp_board_i2c_set_baudrate(hz);
        i2c_channel.state = 0;
        i2c_clock_set = true;
        uint8_t payload[4];
        write_u32(payload, i2c_channel.clock_hz);
        prepare_response(request, 0, 0, 0, target, payload, sizeof(payload));
        return;
    }

    if (cmd == 0x22u) {
        if (length != 10 || read_u16(&request[4]) != 0 ||
            read_u16(&request[6]) != 0 || target != 0) {
            queue_status(request, 0x01);
            return;
        }
        i2c_channel.controls++;
        i2c_channel.state = 2;
        ohbp_board_i2c_init(i2c_channel.clock_hz);
        i2c_channel.state = i2c_clock_set ? 0 : 3;
        prepare_response(request, 0, 0, 0, target, NULL, 0);
        return;
    }

    if (cmd != 0x20u) {
        queue_status(request, 0x03);
        return;
    }

    uint16_t write_count = read_u16(&request[4]);
    uint16_t read_count = read_u16(&request[6]);
    if (target & 0x8000u) {
        queue_status(request, 0x04);
        return;
    }
    if ((target & 0x7c00u) != 0 ||
        (target & 0x03ffu) < 0x08u || (target & 0x03ffu) > 0x77u) {
        queue_status(request, 0x05);
        return;
    }
    if (write_count == 0xffffu || read_count == 0xffffu) {
        queue_status(request, 0x04);
        return;
    }
    if (length != 10u + write_count) {
        queue_status(request, 0x01);
        return;
    }
    if (write_count > 54u || read_count > 54u || 10u + write_count > length) {
        queue_status(request, 0x06);
        return;
    }

    if (write_count == 0u && read_count == 0u) {
        i2c_probe_result_t result = execute_write_probe((uint8_t)target);
        if (result.started) i2c_channel.transactions++;
        if (result.status >= 0x10u) i2c_channel.faults++;
        prepare_response(request, result.status, 0, 0, target, NULL, 0);
        return;
    }

    i2c_channel.transactions++;
    uint8_t rx[54];
    memset(rx, 0, sizeof(rx));
    int result;
    bool write_phase_completed = false;
    if (write_count && read_count) {
        result = i2c_write_blocking(i2c0, target, &request[10], write_count, true);
        if (result == write_count) {
            write_phase_completed = true;
            result = i2c_read_blocking(i2c0, target, rx, read_count, false);
        }
    } else if (write_count) {
        result = i2c_write_blocking(i2c0, target, &request[10], write_count, false);
        write_phase_completed = result == write_count;
    } else if (read_count) {
        result = i2c_read_blocking(i2c0, target, rx, read_count, false);
    } else {
        result = 0;
    }

    if (result < 0) {
        i2c_channel.faults++;
        i2c_channel.state = 1;
        uint16_t uncertain_write = write_count
                                       ? (write_phase_completed ? write_count : 0xffffu)
                                       : 0;
        uint16_t uncertain_read = read_count
                                      ? ((write_count && !write_phase_completed)
                                             ? 0
                                             : 0xffffu)
                                      : 0;
        prepare_response(request, 0x15, uncertain_write, uncertain_read,
                         target, NULL, 0);
    } else {
        uint16_t confirmed_write = write_count;
        uint16_t confirmed_read = read_count ? (uint16_t)result : 0;
        i2c_channel.tx_bytes += confirmed_write;
        i2c_channel.rx_bytes += confirmed_read;
        prepare_response(request, 0, confirmed_write, confirmed_read,
                         target, rx, confirmed_read);
    }
}

static void prepare_spi_response(const uint8_t *request, uint16_t status,
                                 uint16_t write_count, uint16_t read_count,
                                 uint16_t target, const uint8_t *payload,
                                 uint16_t payload_length)
{
    uint8_t *response = spi_buffer.response;
    memset(response, 0, OHBP_MAX_MESSAGE);
    spi_buffer.response_length = 10 + payload_length;
    write_u16(&response[0], read_u16(&request[0]));
    response[2] = request[2];
    response[3] = (uint8_t)status;
    write_u16(&response[4], write_count);
    write_u16(&response[6], read_count);
    write_u16(&response[8], target);
    if (payload_length) memcpy(&response[10], payload, payload_length);
    spi_buffer.response_sent = 0;
    spi_buffer.pending_sequence = read_u16(request);
}

static void queue_spi_status(const uint8_t *request, uint8_t status)
{
    prepare_spi_response(request, status, 0, 0, read_u16(&request[8]), NULL, 0);
}

static void execute_spi_request(const uint8_t *request, uint16_t length)
{
    uint8_t command = request[2];
    uint16_t target = read_u16(&request[8]);
    uint16_t write_count = read_u16(&request[4]);
    uint16_t read_count = read_u16(&request[6]);

    if (command < 0x40u || command > 0x43u) {
        queue_spi_status(request, 0x03);
        return;
    }
    if (spi_channel.state == 3 && command != 0x41u &&
        command != 0x42u && command != 0x43u) {
        queue_spi_status(request, 0x0b);
        return;
    }
    if (spi_channel.state == 1 && command != 0x42u) {
        queue_spi_status(request, 0x0a);
        return;
    }
    if (spi_channel.state == 2) {
        queue_spi_status(request, 0x0a);
        return;
    }

    if (command == 0x41u) {
        if (length != 14 || write_count != 0 || read_count != 0 || target != 0) {
            queue_spi_status(request, 0x01);
            return;
        }
        uint32_t requested_hz = read_u32(&request[10]);
        if (requested_hz < 20000u) {
            queue_spi_status(request, 0x05);
            return;
        }
        if (requested_hz > 1000000u) requested_hz = 1000000u;
        spi_channel.controls++;
        spi_channel.clock_hz = ohbp_board_spi_set_baudrate(requested_hz);
        spi_channel.state = 0;
        spi_clock_set = true;
        uint8_t payload[4];
        write_u32(payload, spi_channel.clock_hz);
        prepare_spi_response(request, 0, 0, 0, target, payload, sizeof(payload));
        return;
    }

    if (command == 0x42u) {
        if (length != 10 || write_count != 0 || read_count != 0 || target != 0) {
            queue_spi_status(request, 0x01);
            return;
        }
        spi_channel.controls++;
        spi_channel.state = 2;
        ohbp_board_spi_init(spi_channel.clock_hz);
        spi_channel.state = spi_clock_set ? 0 : 3;
        prepare_spi_response(request, 0, 0, 0, target, NULL, 0);
        return;
    }

    if (command == 0x43u) {
        if (length != 15 || write_count != 0 || read_count != 0 || target != 0 ||
            (request[11] & 0xfcu) != 0) {
            queue_spi_status(request, 0x01);
            return;
        }
        if ((request[10] & (uint8_t)~((1u << OHBP_SPI_CS_COUNT) - 1u)) != 0) {
            queue_spi_status(request, 0x05);
            return;
        }
        uint16_t post_delay = read_u16(&request[12]);
        uint8_t word_delay = request[14];
        if (word_delay == 0xffu) {
            queue_spi_status(request, 0x05);
            return;
        }
        if (request[10] != 0 || request[11] != 0 ||
            post_delay != 0 || word_delay != 0) {
            queue_spi_status(request, 0x04);
            return;
        }
        spi_channel.controls++;
        prepare_spi_response(request, 0, 0, 0, target, &request[10], 5);
        return;
    }

    if (command != 0x40u) {
        queue_spi_status(request, 0x03);
        return;
    }

    if ((target & 0xe000u) != 0 || (target & 0xffu) >= OHBP_SPI_CS_COUNT ||
        (write_count == 0 && read_count == 0) ||
        write_count == 0xffffu || read_count == 0xffffu) {
        queue_spi_status(request, 0x05);
        return;
    }
    if ((target & 0x0800u) != 0) {
        queue_spi_status(request, 0x04); /* Fixed active-low chip selects. */
        return;
    }
    if ((target & 0x0400u) != 0) {
        queue_spi_status(request, 0x04); /* LSB-first is not supported. */
        return;
    }
    if (length != 11u + write_count) {
        queue_spi_status(request, 0x01);
        return;
    }
    if (write_count > OHBP_MAX_MESSAGE - 11u ||
        read_count > OHBP_MAX_MESSAGE - 10u) {
        queue_spi_status(request, 0x06);
        return;
    }

    uint16_t half_duplex = (target & 0x1000u) != 0;
    uint16_t clock_count;
    if (write_count && read_count && half_duplex) {
        clock_count = write_count + read_count;
    } else {
        clock_count = write_count > read_count ? write_count : read_count;
    }
    if (clock_count > OHBP_SPI_MAX_EXCHANGE) {
        queue_spi_status(request, 0x06);
        return;
    }

    for (uint16_t i = 0; i < clock_count; ++i) {
        spi_tx[i] = i < write_count ? request[11 + i] : request[10];
    }
    uint8_t mode = (uint8_t)((target >> 8) & 0x03u);
    spi_set_format(spi0, 8, (spi_cpol_t)(mode >> 1),
                   (spi_cpha_t)(mode & 1u), SPI_MSB_FIRST);
    spi_channel.transactions++;
    uint8_t cs_pin = (target & 0xffu) == 0 ? OHBP_SPI_CS0_PIN : OHBP_SPI_CS1_PIN;
    gpio_put(cs_pin, 0);
    int transferred = spi_write_read_blocking(spi0, spi_tx, spi_rx, clock_count);
    gpio_put(cs_pin, 1);

    if (transferred != clock_count) {
        spi_channel.faults++;
        spi_channel.state = 1;
        prepare_spi_response(request, 0x15,
                             write_count ? 0xffffu : 0,
                             read_count ? 0xffffu : 0,
                             target, NULL, 0);
        return;
    }

    uint16_t rx_offset = (write_count && read_count && half_duplex) ? write_count : 0;
    spi_channel.tx_bytes += write_count;
    spi_channel.rx_bytes += read_count;
    prepare_spi_response(request, 0, write_count, read_count, target,
                         read_count ? &spi_rx[rx_offset] : NULL, read_count);
}

static void dispatch_pending_requests(void)
{
    if (i2c_buffer.request_ready) {
        if (i2c_buffer.has_last_sequence &&
            read_u16(i2c_buffer.request) == i2c_buffer.last_sequence) {
            queue_status(i2c_buffer.request, 0x08);
        } else {
            execute_i2c_request(i2c_buffer.request, i2c_buffer.request_length);
        }
        i2c_buffer.request_ready = false;
        i2c_buffer.request_length = 0;
    }

    if (spi_buffer.request_ready) {
        if (spi_buffer.has_last_sequence &&
            read_u16(spi_buffer.request) == spi_buffer.last_sequence) {
            queue_spi_status(spi_buffer.request, 0x08);
        } else {
            execute_spi_request(spi_buffer.request, spi_buffer.request_length);
        }
        spi_buffer.request_ready = false;
        spi_buffer.request_length = 0;
    }
}

static bool receive_report(ohbp_channel_buffer_t *channel, uint16_t *discards,
                           const uint8_t report[64])
{
    ohbp_frame_result_t result = ohbp_channel_buffer_receive(channel, report);
    if (result == OHBP_FRAME_PARTIAL) return false;
    if (result != OHBP_FRAME_COMPLETE) {
        *discards += result == OHBP_FRAME_INVALID_WITH_PARTIAL ? 2u : 1u;
        return false;
    }
    return true;
}

uint16_t tud_hid_get_report_cb(uint8_t instance, uint8_t report_id,
                               hid_report_type_t report_type,
                               uint8_t *buffer, uint16_t reqlen)
{
    (void)instance;
    if (report_type != HID_REPORT_TYPE_FEATURE || reqlen < 63) return 0;

    memset(buffer, 0, reqlen);
    if (report_id == OHBP_REPORT_IDENTITY) {
        build_identity(buffer);
    } else if (report_id == OHBP_REPORT_I2C_INFO) {
        build_i2c_info(buffer);
    } else if (report_id == OHBP_REPORT_SPI_INFO) {
        build_spi_info(buffer);
    } else if (report_id == OHBP_REPORT_RESET) {
        buffer[0] = rebooting ? 1 : 0;
    } else {
        return 0;
    }
    return 63;
}

void tud_hid_set_report_cb(uint8_t instance, uint8_t report_id,
                           hid_report_type_t report_type,
                           uint8_t const *buffer, uint16_t bufsize)
{
    (void)instance;
    if (report_type == HID_REPORT_TYPE_OUTPUT) {
        if (rebooting) return;
        uint8_t report[64] = {0};
        if (!decode_hid_output(report_id, buffer, bufsize, report)) {
            uint8_t id = report_id ? report_id : (bufsize ? buffer[0] : 0);
            if (id == OHBP_REPORT_I2C_DATA) i2c_channel.discards++;
            if (id == OHBP_REPORT_SPI_DATA) spi_channel.discards++;
            return;
        }
        if (report[0] == OHBP_REPORT_I2C_DATA) {
            if (receive_report(&i2c_buffer, &i2c_channel.discards, report)) {
                i2c_request_cutoff = time_us_64() + (OHBP_OPERATION_MS - 5u) * 1000u;
            }
        } else if (report[0] == OHBP_REPORT_SPI_DATA) {
            (void)receive_report(&spi_buffer, &spi_channel.discards, report);
        }
        return;
    }

    if (report_type == HID_REPORT_TYPE_FEATURE && report_id == OHBP_REPORT_RESET &&
        bufsize == 63 && buffer[0] == 1) {
        for (uint16_t i = 1; i < bufsize; ++i) {
            if (buffer[i] != 0) return;
        }
        rebooting = true;
        watchdog_reboot(0, 0, 100);
    }
}

static bool send_channel_response(ohbp_channel_buffer_t *channel, uint8_t report_id)
{
    uint8_t frame[64];
    if (!tud_hid_ready() ||
        !ohbp_channel_buffer_response_frame(channel, report_id, frame)) {
        return false;
    }
    if (tud_hid_report(report_id, &frame[1], 63)) {
        (void)ohbp_channel_buffer_commit_frame(channel);
        return true;
    }
    return false;
}

static void send_ready_response(void)
{
    if (rebooting || !tud_hid_ready()) return;
    if (send_spi_first) {
        if (!send_channel_response(&spi_buffer, OHBP_REPORT_SPI_DATA))
            send_channel_response(&i2c_buffer, OHBP_REPORT_I2C_DATA);
    } else {
        if (!send_channel_response(&i2c_buffer, OHBP_REPORT_I2C_DATA))
            send_channel_response(&spi_buffer, OHBP_REPORT_SPI_DATA);
    }
    send_spi_first = !send_spi_first;
}

void tud_hid_report_complete_cb(uint8_t instance, uint8_t const *report, uint16_t len)
{
    (void)instance;
    (void)report;
    (void)len;
}

void tud_mount_cb(void)
{
    i2c_channel.session_id = next_session_id++;
    if (next_session_id == 0) next_session_id = 1;
    clear_channel_session();
}

void tud_umount_cb(void)
{
    clear_channel_session();
}

void tud_suspend_cb(bool remote_wakeup_en)
{
    (void)remote_wakeup_en;
}

void tud_resume_cb(void)
{
}

static void usb_owner_task(void *argument)
{
    (void)argument;
    reset_block(RESETS_RESET_USBCTRL_BITS);
    vTaskDelay(pdMS_TO_TICKS(OHBP_USB_DISCONNECT_MS));
    if (!tusb_init()) panic("Failed to initialize USB");
    TickType_t last_wake = xTaskGetTickCount();
    for (;;) {
        tud_task();
        dispatch_pending_requests();
        send_ready_response();
        vTaskDelayUntil(&last_wake, pdMS_TO_TICKS(1u));
    }
}

void ohbp_usb_task_start(void)
{
    i2c_channel.session_id = next_session_id++;
    if (next_session_id == 0) next_session_id = 1;
    clear_channel_session();
    TaskHandle_t task = xTaskCreateStatic(
        usb_owner_task, "ohbp_usb", OHBP_USB_TASK_STACK_SIZE, NULL,
        tskIDLE_PRIORITY + 1u, usb_task_stack, &usb_task_control_block);
    if (task == NULL) panic("Failed to create OpenHIDBus USB task");
    vTaskCoreAffinitySet(task, 1u);
}
