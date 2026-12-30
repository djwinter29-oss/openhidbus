// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#ifndef OHBP_CAPABILITIES_H
#define OHBP_CAPABILITIES_H

#include "protocol/ohbp_wire.h"

/*
 * Single capability description for this board. Device Identity, INFO,
 * request validation and storage reservations derive from these values.
 */
#define OHBP_I2C_CHANNEL_COUNT 1u
#define OHBP_SPI_CHANNEL_COUNT 1u

#define OHBP_I2C_OPERATION_MS 100u
#define OHBP_I2C_CUTOFF_RESERVE_US 5000u
#define OHBP_I2C_DEFAULT_CLOCK_HZ 100000u
#define OHBP_I2C_MIN_CLOCK_HZ 25000u
#define OHBP_I2C_MAX_CLOCK_HZ 1000000u
#define OHBP_I2C_MAX_WRITE 54u
#define OHBP_I2C_MAX_READ 54u

#define OHBP_SPI_OPERATION_MS 250u
#define OHBP_SPI_CUTOFF_RESERVE_US 5000u
#define OHBP_SPI_DEFAULT_CLOCK_HZ 100000u
#define OHBP_SPI_MIN_CLOCK_HZ 20000u
#define OHBP_SPI_CLOCK_CEILING_HZ 1000000u
#define OHBP_SPI_MAX_WRITE (OHBP_MAX_MESSAGE - 11u)
#define OHBP_SPI_MAX_READ (OHBP_MAX_MESSAGE - 10u)
#define OHBP_SPI_MAX_EXCHANGE 246u
#define OHBP_SPI_CS_COUNT 2u

#endif
