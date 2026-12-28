// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "hardware/clocks.h"
#include "hardware/i2c.h"
#include "hardware/spi.h"
#include "hardware/watchdog.h"
#include "pico/stdlib.h"
#include "pico/unique_id.h"
#include "tusb.h"
#include "hid_output.h"
#include "i2c_probe.h"

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#define OHBP_REPORT_IDENTITY 0x01u
#define OHBP_REPORT_RESET 0x02u
#define OHBP_REPORT_I2C_INFO 0x20u
#define OHBP_REPORT_I2C_DATA 0x21u
#define OHBP_REPORT_SPI_INFO 0x40u
#define OHBP_REPORT_SPI_DATA 0x41u
#define OHBP_MAX_MESSAGE 256u
#define OHBP_OPERATION_MS 100u
#define OHBP_SPI_OPERATION_MS 250u
#define OHBP_I2C_SDA_PIN 4u
#define OHBP_I2C_SCL_PIN 5u
#define OHBP_SPI_RX_PIN 16u
#define OHBP_SPI_SCK_PIN 18u
#define OHBP_SPI_TX_PIN 19u
#define OHBP_SPI_CS0_PIN 17u
#define OHBP_SPI_CS1_PIN 21u
#define OHBP_SPI_CS_COUNT 2u
#define OHBP_SPI_MAX_EXCHANGE 246u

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
static uint8_t partial[OHBP_MAX_MESSAGE];
static uint16_t partial_length;
static uint8_t expected_fragment_index;
static bool partial_started;
static bool channel_busy;
static bool i2c_request_ready;
#ifdef OHBP_EXPERIMENTAL_GPIO_PROBE
static uint64_t i2c_request_cutoff;
#endif

static uint8_t response[OHBP_MAX_MESSAGE];
static uint16_t response_length;
static uint16_t response_sent;
static uint16_t last_i2c_sequence;
static uint16_t pending_i2c_sequence;
static bool has_last_i2c_sequence;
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
static uint8_t spi_partial[OHBP_MAX_MESSAGE];
static uint16_t spi_partial_length;
static uint8_t spi_expected_fragment_index;
static bool spi_partial_started;
static bool spi_channel_busy;
static bool spi_request_ready;
static uint8_t spi_response[OHBP_MAX_MESSAGE];
static uint16_t spi_response_length;
static uint16_t spi_response_sent;
static uint16_t last_spi_sequence;
static uint16_t pending_spi_sequence;
static bool has_last_spi_sequence;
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
    partial_length = 0;
    partial_started = false;
    i2c_request_ready = false;
    channel_busy = false;
    response_length = 0;
    response_sent = 0;
    last_i2c_sequence = 0;
    pending_i2c_sequence = 0;
    has_last_i2c_sequence = false;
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
    spi_partial_length = 0;
    spi_partial_started = false;
    spi_request_ready = false;
    spi_channel_busy = false;
    spi_response_length = 0;
    spi_response_sent = 0;
    last_spi_sequence = 0;
    pending_spi_sequence = 0;
    has_last_spi_sequence = false;
    spi_clock_set = false;
}

static void build_identity(uint8_t report[64])
{
    memset(report, 0, 63);
    memcpy(&report[0], "OHB1", 4);
    report[4] = 1;
    write_u16(&report[5], i2c_channel.session_id);
    memcpy(&report[7], "Pico 2", 6);
    memcpy(&report[15], "RP2350", 6);
    report[26] = 1;
    report[27] = 1;
}

static void build_i2c_info(uint8_t report[64])
{
    memset(report, 0, 63);
    report[0] = i2c_channel.state;
    report[1] = 0x02; /* write-read */
#ifdef OHBP_EXPERIMENTAL_GPIO_PROBE
    report[1] |= 0x04; /* experimental write-direction probe */
#endif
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
    memset(response, 0, OHBP_MAX_MESSAGE);
    response_length = 10 + payload_length;
    write_u16(&response[0], read_u16(&request[0]));
    response[2] = request[2];
    response[3] = (uint8_t)status;
    write_u16(&response[4], write_count);
    write_u16(&response[6], read_count);
    write_u16(&response[8], target);
    if (payload_length) memcpy(&response[10], payload, payload_length);
    response_sent = 0;
    pending_i2c_sequence = read_u16(request);
}

static void queue_status(const uint8_t *request, uint8_t status)
{
    prepare_response(request, status, 0, 0, read_u16(&request[8]), NULL, 0);
}

#ifdef OHBP_EXPERIMENTAL_GPIO_PROBE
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
#endif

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
        i2c_channel.clock_hz = i2c_set_baudrate(i2c0, hz);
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
        i2c_init(i2c0, i2c_channel.clock_hz);
        gpio_set_function(OHBP_I2C_SDA_PIN, GPIO_FUNC_I2C);
        gpio_set_function(OHBP_I2C_SCL_PIN, GPIO_FUNC_I2C);
        gpio_pull_up(OHBP_I2C_SDA_PIN);
        gpio_pull_up(OHBP_I2C_SCL_PIN);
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
#ifdef OHBP_EXPERIMENTAL_GPIO_PROBE
        i2c_probe_result_t result = execute_write_probe((uint8_t)target);
        if (result.started) i2c_channel.transactions++;
        if (result.status >= 0x10u) i2c_channel.faults++;
        prepare_response(request, result.status, 0, 0, target, NULL, 0);
#else
        queue_status(request, 0x04);
#endif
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
    memset(spi_response, 0, sizeof(spi_response));
    spi_response_length = 10 + payload_length;
    write_u16(&spi_response[0], read_u16(&request[0]));
    spi_response[2] = request[2];
    spi_response[3] = (uint8_t)status;
    write_u16(&spi_response[4], write_count);
    write_u16(&spi_response[6], read_count);
    write_u16(&spi_response[8], target);
    if (payload_length) memcpy(&spi_response[10], payload, payload_length);
    spi_response_sent = 0;
    pending_spi_sequence = read_u16(request);
}

static void queue_spi_status(const uint8_t *request, uint8_t status)
{
    prepare_spi_response(request, status, 0, 0, read_u16(&request[8]), NULL, 0);
}

static void init_spi_pins(void)
{
    spi_init(spi0, spi_channel.clock_hz);
    gpio_set_function(OHBP_SPI_RX_PIN, GPIO_FUNC_SPI);
    gpio_set_function(OHBP_SPI_SCK_PIN, GPIO_FUNC_SPI);
    gpio_set_function(OHBP_SPI_TX_PIN, GPIO_FUNC_SPI);
    gpio_init(OHBP_SPI_CS0_PIN);
    gpio_init(OHBP_SPI_CS1_PIN);
    gpio_pull_up(OHBP_SPI_CS0_PIN);
    gpio_pull_up(OHBP_SPI_CS1_PIN);
    gpio_put(OHBP_SPI_CS0_PIN, 1);
    gpio_put(OHBP_SPI_CS1_PIN, 1);
    gpio_set_dir(OHBP_SPI_CS0_PIN, GPIO_OUT);
    gpio_set_dir(OHBP_SPI_CS1_PIN, GPIO_OUT);
    spi_set_format(spi0, 8, SPI_CPOL_0, SPI_CPHA_0, SPI_MSB_FIRST);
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
        spi_channel.clock_hz = spi_set_baudrate(spi0, requested_hz);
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
        init_spi_pins();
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

static void process_complete_message(void)
{
    if (partial_length < 10) {
        i2c_channel.discards++;
        partial_length = 0;
        partial_started = false;
        return;
    }
    if (read_u16(partial) == 0) {
        i2c_channel.discards++;
        partial_length = 0;
        partial_started = false;
        return;
    }
    channel_busy = true;
#ifdef OHBP_EXPERIMENTAL_GPIO_PROBE
    i2c_request_cutoff = time_us_64() + (OHBP_OPERATION_MS - 5u) * 1000u;
#endif
    i2c_request_ready = true;
    partial_started = false;
}

static void process_complete_spi_message(void)
{
    if (spi_partial_length < 10 || read_u16(spi_partial) == 0) {
        spi_channel.discards++;
        spi_partial_length = 0;
        spi_partial_started = false;
        return;
    }
    spi_channel_busy = true;
    spi_request_ready = true;
    spi_partial_started = false;
}

static void dispatch_pending_requests(void)
{
    if (i2c_request_ready) {
        if (has_last_i2c_sequence &&
            read_u16(partial) == last_i2c_sequence) {
            queue_status(partial, 0x08);
        } else {
            execute_i2c_request(partial, partial_length);
        }
        i2c_request_ready = false;
        partial_length = 0;
    }

    if (spi_request_ready) {
        if (has_last_spi_sequence &&
            read_u16(spi_partial) == last_spi_sequence) {
            queue_spi_status(spi_partial, 0x08);
        } else {
            execute_spi_request(spi_partial, spi_partial_length);
        }
        spi_request_ready = false;
        spi_partial_length = 0;
    }
}

static void receive_report(const uint8_t report[64])
{
    if (report[0] != OHBP_REPORT_I2C_DATA) return;
    uint8_t flags = report[1];
    uint8_t index = report[2];
    uint8_t fragment_length = report[3];

    if ((flags & 0xfcu) || fragment_length == 0 || fragment_length > 60 ||
        (fragment_length < 60 && !(flags & 0x02u))) {
        i2c_channel.discards++;
        partial_length = 0;
        partial_started = false;
        return;
    }
    for (uint8_t i = (uint8_t)(4 + fragment_length); i < 64; ++i) {
        if (report[i] != 0) {
            i2c_channel.discards++;
            partial_length = 0;
            partial_started = false;
            return;
        }
    }

    if (flags & 0x01u) {
        if (index != 0) {
            i2c_channel.discards++;
            partial_length = 0;
            partial_started = false;
            return;
        }
        partial_length = 0;
        partial_started = true;
        expected_fragment_index = 1;
    } else {
        if (!partial_started || index != expected_fragment_index) {
            i2c_channel.discards++;
            partial_length = 0;
            partial_started = false;
            return;
        }
        expected_fragment_index++;
    }

    if (partial_length + fragment_length > OHBP_MAX_MESSAGE) {
        i2c_channel.discards++;
        partial_length = 0;
        partial_started = false;
        return;
    }
    memcpy(&partial[partial_length], &report[4], fragment_length);
    partial_length += fragment_length;

    if (flags & 0x02u) process_complete_message();
}

static void receive_spi_report(const uint8_t report[64])
{
    if (report[0] != OHBP_REPORT_SPI_DATA) return;
    uint8_t flags = report[1];
    uint8_t index = report[2];
    uint8_t fragment_length = report[3];

    if ((flags & 0xfcu) || fragment_length == 0 || fragment_length > 60 ||
        (fragment_length < 60 && !(flags & 0x02u))) {
        spi_channel.discards++;
        spi_partial_length = 0;
        spi_partial_started = false;
        return;
    }
    for (uint8_t i = (uint8_t)(4 + fragment_length); i < 64; ++i) {
        if (report[i] != 0) {
            spi_channel.discards++;
            spi_partial_length = 0;
            spi_partial_started = false;
            return;
        }
    }
    if (flags & 0x01u) {
        if (index != 0) {
            spi_channel.discards++;
            spi_partial_length = 0;
            spi_partial_started = false;
            return;
        }
        spi_partial_length = 0;
        spi_partial_started = true;
        spi_expected_fragment_index = 1;
    } else {
        if (!spi_partial_started || index != spi_expected_fragment_index) {
            spi_channel.discards++;
            spi_partial_length = 0;
            spi_partial_started = false;
            return;
        }
        spi_expected_fragment_index++;
    }
    if (spi_partial_length + fragment_length > OHBP_MAX_MESSAGE) {
        spi_channel.discards++;
        spi_partial_length = 0;
        spi_partial_started = false;
        return;
    }
    memcpy(&spi_partial[spi_partial_length], &report[4], fragment_length);
    spi_partial_length += fragment_length;
    if (flags & 0x02u) process_complete_spi_message();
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
        uint8_t report[64] = {0};
        if (!decode_hid_output(report_id, buffer, bufsize, report)) {
            uint8_t id = report_id ? report_id : (bufsize ? buffer[0] : 0);
            if (id == OHBP_REPORT_I2C_DATA) i2c_channel.discards++;
            if (id == OHBP_REPORT_SPI_DATA) spi_channel.discards++;
            return;
        }
        if (report[0] == OHBP_REPORT_I2C_DATA) {
            if (!channel_busy && !rebooting) receive_report(report);
            else i2c_channel.discards++;
        } else if (report[0] == OHBP_REPORT_SPI_DATA) {
            if (!spi_channel_busy && !rebooting) receive_spi_report(report);
            else spi_channel.discards++;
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

static bool send_i2c_response(void)
{
    if (!channel_busy || response_length == 0 || !tud_hid_ready()) return false;

    uint8_t frame[64];
    memset(frame, 0, sizeof(frame));
    uint16_t remaining = response_length - response_sent;
    uint8_t length = remaining > 60 ? 60 : (uint8_t)remaining;
    frame[0] = OHBP_REPORT_I2C_DATA;
    frame[1] = (uint8_t)((response_sent == 0 ? 0x01u : 0u) |
                         (length == remaining ? 0x02u : 0u));
    frame[2] = (uint8_t)(response_sent / 60);
    frame[3] = length;
    memcpy(&frame[4], &response[response_sent], length);

    if (tud_hid_report(OHBP_REPORT_I2C_DATA, &frame[1], 63)) {
        response_sent += length;
        if (response_sent == response_length) {
            last_i2c_sequence = pending_i2c_sequence;
            has_last_i2c_sequence = true;
            channel_busy = false;
            response_length = 0;
            response_sent = 0;
        }
        return true;
    }
    return false;
}

static bool send_spi_response(void)
{
    if (!spi_channel_busy || spi_response_length == 0 || !tud_hid_ready()) {
        return false;
    }

    uint8_t frame[64] = {0};
    uint16_t remaining = spi_response_length - spi_response_sent;
    uint8_t length = remaining > 60 ? 60 : (uint8_t)remaining;
    frame[0] = OHBP_REPORT_SPI_DATA;
    frame[1] = (uint8_t)((spi_response_sent == 0 ? 0x01u : 0u) |
                         (length == remaining ? 0x02u : 0u));
    frame[2] = (uint8_t)(spi_response_sent / 60);
    frame[3] = length;
    memcpy(&frame[4], &spi_response[spi_response_sent], length);

    if (tud_hid_report(OHBP_REPORT_SPI_DATA, &frame[1], 63)) {
        spi_response_sent += length;
        if (spi_response_sent == spi_response_length) {
            last_spi_sequence = pending_spi_sequence;
            has_last_spi_sequence = true;
            spi_channel_busy = false;
            spi_response_length = 0;
            spi_response_sent = 0;
        }
        return true;
    }
    return false;
}

static void send_ready_response(void)
{
    if (rebooting || !tud_hid_ready()) return;
    if (send_spi_first) {
        if (!send_spi_response()) send_i2c_response();
    } else {
        if (!send_i2c_response()) send_spi_response();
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

int main(void)
{
    i2c_channel.session_id = next_session_id++;
    if (next_session_id == 0) next_session_id = 1;
    clear_channel_session();
    i2c_init(i2c0, i2c_channel.clock_hz);
    gpio_set_function(OHBP_I2C_SDA_PIN, GPIO_FUNC_I2C);
    gpio_set_function(OHBP_I2C_SCL_PIN, GPIO_FUNC_I2C);
    gpio_pull_up(OHBP_I2C_SDA_PIN);
    gpio_pull_up(OHBP_I2C_SCL_PIN);
    init_spi_pins();
    tusb_init();

    while (true) {
        tud_task();
        dispatch_pending_requests();
        send_ready_response();
        tight_loop_contents();
    }
}
