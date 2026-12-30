// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#ifndef OHBP_WIRE_H
#define OHBP_WIRE_H

#include <stdint.h>

/* Wire values from the protocol reference shared by firmware modules. */

#define OHBP_MAX_MESSAGE 256u
#define OHBP_REPORT_SIZE 64u
#define OHBP_REPORT_DATA_SIZE 63u
#define OHBP_FRAME_DATA_SIZE 60u

#define OHBP_REPORT_IDENTITY 0x01u
#define OHBP_REPORT_RESET 0x02u
#define OHBP_REPORT_I2C_INFO 0x20u
#define OHBP_REPORT_I2C_DATA 0x21u
#define OHBP_REPORT_SPI_INFO 0x40u
#define OHBP_REPORT_SPI_DATA 0x41u

#define OHBP_STATUS_OK 0x00u
#define OHBP_STATUS_MALFORMED 0x01u
#define OHBP_STATUS_UNKNOWN_COMMAND 0x03u
#define OHBP_STATUS_UNSUPPORTED 0x04u
#define OHBP_STATUS_INVALID 0x05u
#define OHBP_STATUS_LIMIT 0x06u
#define OHBP_STATUS_DUPLICATE 0x08u
#define OHBP_STATUS_RESOURCE_BUSY 0x09u
#define OHBP_STATUS_CONTROLLER_INHIBITED 0x0au
#define OHBP_STATUS_CLOCK_NOT_SET 0x0bu
#define OHBP_STATUS_INTERNAL 0x15u

static inline uint16_t ohbp_read_u16(const uint8_t *p)
{
    return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}

static inline uint32_t ohbp_read_u32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static inline void ohbp_write_u16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}

static inline void ohbp_write_u32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
    p[2] = (uint8_t)(v >> 16);
    p[3] = (uint8_t)(v >> 24);
}

#endif
