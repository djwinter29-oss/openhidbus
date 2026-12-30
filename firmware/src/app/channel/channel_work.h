// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#ifndef OHBP_CHANNEL_WORK_H
#define OHBP_CHANNEL_WORK_H

#include <stdbool.h>
#include <stdint.h>

#include "protocol/channel_buffer.h"

/*
 * Interface between the channel task runtime and the per-bus channel
 * protocol modules. Only the channel modules include this header.
 */

typedef struct ohbp_channel ohbp_channel_t;

/* Committed channel state published in INFO. */
typedef struct {
    uint8_t state;
    uint32_t clock_hz;
    bool clock_set;
    /* True only when this board has confirmed that recovery is safe. */
    bool reset_safe;
    uint16_t controls;
    uint32_t transactions;
    uint32_t tx_bytes;
    uint32_t rx_bytes;
    uint16_t faults;
    uint16_t discards;
} ohbp_channel_status_t;

/* Private storage for the request a channel task is executing. Everything
 * below the request is published only with the response. */
typedef struct {
    ohbp_channel_t *channel;
    ohbp_channel_request_t request;
    uint8_t response[OHBP_MAX_MESSAGE];
    uint16_t response_length;
    uint16_t tx_add;
    uint16_t rx_add;
    uint16_t faults_add;
    bool set_state;
    uint8_t state;
    bool set_clock;
    uint32_t clock_hz;
    bool clear_reset_safe;
} ohbp_channel_work_t;

ohbp_channel_status_t ohbp_channel_work_snapshot(const ohbp_channel_work_t *work);
/* Execution entry: orders the first bus action against session cutover,
 * transport restriction and accepted reboot, and publishes the entry counts.
 * A refused entry leaves the bus untouched and prepares no response. */
bool ohbp_channel_work_enter(ohbp_channel_work_t *work, uint16_t controls,
                             uint32_t transactions, bool resetting);
void ohbp_channel_work_count_transaction(ohbp_channel_work_t *work);
/* Execution cutoff measured from request acceptance. */
uint64_t ohbp_channel_work_cutoff(const ohbp_channel_work_t *work,
                                  uint32_t operation_ms, uint32_t reserve_us);
void ohbp_channel_work_respond(ohbp_channel_work_t *work, uint8_t status,
                               uint16_t write_count, uint16_t read_count,
                               const uint8_t *payload, uint16_t payload_length);
void ohbp_channel_work_respond_status(ohbp_channel_work_t *work, uint8_t status);

/* Per-bus channel protocol, implemented by i2c_channel.c and spi_channel.c. */
void ohbp_i2c_channel_execute(ohbp_channel_work_t *work);
void ohbp_i2c_channel_build_info(const ohbp_channel_status_t *status,
                                 uint16_t session_id, uint8_t report[63]);
/* Validate the board's SPI clock limits; false if they cannot be advertised. */
bool ohbp_spi_channel_init(void);
void ohbp_spi_channel_execute(ohbp_channel_work_t *work);
void ohbp_spi_channel_build_info(const ohbp_channel_status_t *status,
                                 uint16_t session_id, uint8_t report[63]);

#endif
