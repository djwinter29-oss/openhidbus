// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "request_validation.h"

#include "channel_buffer.h"
#include "config/board.h"

bool ohbp_should_start_reboot(bool rebooting, const uint8_t *report, uint16_t length)
{
    if (rebooting || length != 63u || report[0] != 1u) return false;
    for (uint16_t i = 1; i < length; ++i) {
        if (report[i] != 0) return false;
    }
    return true;
}

#define OHBP_STATUS_OK 0x00u
#define OHBP_STATUS_MALFORMED 0x01u
#define OHBP_STATUS_UNKNOWN_COMMAND 0x03u
#define OHBP_STATUS_UNSUPPORTED 0x04u
#define OHBP_STATUS_INVALID 0x05u
#define OHBP_STATUS_LIMIT 0x06u
#define OHBP_STATUS_CONTROLLER_INHIBITED 0x0au
#define OHBP_STATUS_CLOCK_NOT_SET 0x0bu

#define OHBP_I2C_MAX_CLOCK_HZ 1000000u
#define OHBP_I2C_MIN_CLOCK_HZ 25000u
#define OHBP_I2C_MAX_WRITE 54u
#define OHBP_I2C_MAX_READ 54u
#define OHBP_SPI_MAX_WRITE (OHBP_MAX_MESSAGE - 11u)
#define OHBP_SPI_MAX_READ (OHBP_MAX_MESSAGE - 10u)
#define OHBP_SPI_MAX_EXCHANGE 246u

static uint16_t read_u16(const uint8_t *p)
{
    return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}

static uint32_t read_u32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

uint8_t ohbp_i2c_clock_rate_is_exact(uint32_t requested_hz,
                                    uint32_t source_hz)
{
    if (requested_hz == 0 || source_hz == 0) return 0;

    /* Match Pico SDK divider checks before changing the controller. */
    uint32_t period = (source_hz + requested_hz / 2u) / requested_hz;
    if (period == 0) return 0;
    uint32_t low_count = period * 3u / 5u;
    uint32_t high_count = period - low_count;
    if (high_count > 0xffffu || low_count > 0xffffu ||
        high_count < 8u || low_count < 8u) {
        return 0;
    }

    uint32_t sda_hold_count =
        requested_hz < 1000000u
            ? ((source_hz * 3u) / 10000000u) + 1u
            : ((source_hz * 3u) / 25000000u) + 1u;
    if (sda_hold_count > low_count - 2u) return 0;

    return source_hz / period == requested_hz && source_hz % period == 0u;
}

uint8_t ohbp_i2c_clock_failure_status(uint32_t committed_hz,
                                     uint32_t restored_hz, uint8_t *state,
                                     uint16_t *faults)
{
    (*faults)++;
    if (restored_hz != committed_hz) {
        *state = 1;
        return 0x15u;
    }
    return 0x14u;
}

static uint8_t validate_i2c_state(uint8_t command, uint8_t state,
                                  uint8_t clock_set, bool reset_safe)
{
    if (state == 1u || state == 2u || state > 3u) {
        return command == 0x22u && state == 1u && reset_safe
                   ? OHBP_STATUS_OK
                   : OHBP_STATUS_CONTROLLER_INHIBITED;
    }
    if (state == 3u && command == 0x20u && !clock_set) {
        return OHBP_STATUS_CLOCK_NOT_SET;
    }
    return OHBP_STATUS_OK;
}

uint8_t ohbp_validate_i2c_request(const uint8_t *request, uint16_t length,
                                  uint8_t state, uint8_t clock_set,
                                  uint32_t source_hz, bool reset_safe)
{
    uint8_t command = request[2];
    if (command != 0x20u && command != 0x21u && command != 0x22u) {
        return OHBP_STATUS_UNKNOWN_COMMAND;
    }

    uint8_t status = OHBP_STATUS_OK;
    if (command == 0x21u || command == 0x22u) {
        if (length != (command == 0x21u ? 14u : 10u) ||
            read_u16(&request[4]) != 0 || read_u16(&request[6]) != 0) {
            return OHBP_STATUS_MALFORMED;
        }
        if (command == 0x21u) {
            uint32_t hz = read_u32(&request[10]);
            if (hz == 0 || hz > OHBP_I2C_MAX_CLOCK_HZ) {
                return OHBP_STATUS_INVALID;
            }
            if (hz < OHBP_I2C_MIN_CLOCK_HZ) {
                return OHBP_STATUS_UNSUPPORTED;
            }
            if (!ohbp_i2c_clock_rate_is_exact(hz, source_hz)) {
                return OHBP_STATUS_UNSUPPORTED;
            }
        }
    } else {
        uint16_t write_count = read_u16(&request[4]);
        uint16_t read_count = read_u16(&request[6]);
        uint16_t expected_length =
            10u + (write_count == 0xffffu ? 0u : write_count);
        if (length != expected_length) {
            return OHBP_STATUS_MALFORMED;
        }

        uint16_t target = read_u16(&request[8]);
        if ((target & 0x7c00u) != 0) {
            return OHBP_STATUS_MALFORMED;
        }

        if (write_count == 0xffffu && read_count != 0) {
            return OHBP_STATUS_INVALID;
        }
        if (write_count == 0xffffu && (target & 0x8000u) != 0) {
            return OHBP_STATUS_INVALID;
        }
        if ((target & 0x8000u) != 0) {
            return OHBP_STATUS_UNSUPPORTED;
        }
        if (target < 0x08u || target > 0x77u) {
            return OHBP_STATUS_INVALID;
        }
        if (write_count == 0xffffu || read_count == 0xffffu) {
            return OHBP_STATUS_UNSUPPORTED;
        }
        if (write_count > OHBP_I2C_MAX_WRITE ||
            read_count > OHBP_I2C_MAX_READ) {
            return OHBP_STATUS_LIMIT;
        }
    }

    status = validate_i2c_state(command, state, clock_set, reset_safe);
    return status;
}

static uint8_t validate_spi_state(uint8_t command, uint8_t state,
                                  uint8_t clock_set, bool reset_safe)
{
    if (state == 1u || state == 2u || state > 3u) {
        return command == 0x42u && state == 1u && reset_safe
                   ? OHBP_STATUS_OK
                   : OHBP_STATUS_CONTROLLER_INHIBITED;
    }
    if (state == 3u && command == 0x40u && !clock_set) {
        return OHBP_STATUS_CLOCK_NOT_SET;
    }
    return OHBP_STATUS_OK;
}

uint8_t ohbp_validate_spi_request(const uint8_t *request, uint16_t length,
                                  uint8_t state, uint8_t clock_set,
                                  bool reset_safe)
{
    uint8_t command = request[2];
    if (command < 0x40u || command > 0x43u) {
        return OHBP_STATUS_UNKNOWN_COMMAND;
    }

    uint16_t write_count = read_u16(&request[4]);
    uint16_t read_count = read_u16(&request[6]);
    uint16_t target = read_u16(&request[8]);

    if (command == 0x41u || command == 0x42u) {
        if (length != (command == 0x41u ? 14u : 10u) ||
            write_count != 0 || read_count != 0) {
            return OHBP_STATUS_MALFORMED;
        }
        if (command == 0x41u) {
            uint32_t requested_hz = read_u32(&request[10]);
            if (requested_hz == 0 || requested_hz < 20000u) {
                return OHBP_STATUS_INVALID;
            }
        }
    } else if (command == 0x43u) {
        if (length != 15u || write_count != 0 || read_count != 0 ||
            target != 0 || (request[11] & 0xfcu) != 0) {
            return OHBP_STATUS_MALFORMED;
        }
        if ((request[10] & (uint8_t)~((1u << OHBP_SPI_CS_COUNT) - 1u)) != 0 ||
            request[14] == 0xffu) {
            return OHBP_STATUS_INVALID;
        }
        if (request[10] != 0 || request[11] != 0 ||
            read_u16(&request[12]) != 0 || request[14] != 0) {
            return OHBP_STATUS_UNSUPPORTED;
        }
    } else {
        if ((target & 0xe000u) != 0 || length != 11u + write_count) {
            return OHBP_STATUS_MALFORMED;
        }
        if ((target & 0xffu) >= OHBP_SPI_CS_COUNT ||
            (write_count == 0 && read_count == 0)) {
            return OHBP_STATUS_INVALID;
        }
        if ((target & 0x0800u) != 0 || (target & 0x0400u) != 0) {
            return OHBP_STATUS_UNSUPPORTED;
        }
        if (write_count > OHBP_SPI_MAX_WRITE ||
            read_count > OHBP_SPI_MAX_READ) {
            return OHBP_STATUS_LIMIT;
        }
        uint16_t clock_count =
            (write_count != 0 && read_count != 0 && (target & 0x1000u) != 0)
                ? (uint16_t)(write_count + read_count)
                : (write_count > read_count ? write_count : read_count);
        if (clock_count > OHBP_SPI_MAX_EXCHANGE) {
            return OHBP_STATUS_LIMIT;
        }
    }

    return validate_spi_state(command, state, clock_set, reset_safe);
}
