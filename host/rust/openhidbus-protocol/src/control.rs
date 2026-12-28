// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

use crate::{Error, SpiInfo, u16le, u32le};

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum ChannelFamily {
    I2c,
    Spi,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct SpiConfiguration {
    pub cs_polarity_mask: u8,
    pub settings: u8,
    pub post_transfer_delay_us: u16,
    pub word_delay_us: u8,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct ControlResult {
    pub status: u8,
    pub clock_hz: Option<u32>,
}

/// A control command and its response context. This does not authorize Output.
pub struct ControlRequest {
    seq: u16,
    command: u8,
    payload: [u8; 5],
    length: usize,
    requested_hz: u32,
    spi_clocks: Option<(u32, u32, u32)>,
}

impl ControlRequest {
    fn new(seq: u16, command: u8) -> Result<Self, Error> {
        if seq == 0 {
            return Err(Error("sequence must be nonzero"));
        }
        Ok(Self {
            seq,
            command,
            payload: [0; 5],
            length: 0,
            requested_hz: 0,
            spi_clocks: None,
        })
    }

    pub fn i2c_clock(seq: u16, hz: u32) -> Result<Self, Error> {
        if !(1..=1_000_000).contains(&hz) {
            return Err(Error("invalid I2C clock"));
        }
        let mut request = Self::new(seq, 0x21)?;
        request.payload[..4].copy_from_slice(&hz.to_le_bytes());
        request.length = 4;
        request.requested_hz = hz;
        Ok(request)
    }

    pub fn spi_clock(seq: u16, ceiling_hz: u32, info: &SpiInfo) -> Result<Self, Error> {
        if info.min_hz == 0
            || info.min_hz > info.clock_hz
            || info.clock_hz > info.max_hz
            || ceiling_hz < info.min_hz
        {
            return Err(Error("invalid SPI clock ceiling or limits"));
        }
        let mut request = Self::new(seq, 0x41)?;
        request.payload[..4].copy_from_slice(&ceiling_hz.to_le_bytes());
        request.length = 4;
        request.requested_hz = ceiling_hz;
        request.spi_clocks = Some((info.min_hz, info.max_hz, info.clock_hz));
        Ok(request)
    }

    pub fn reset(seq: u16, family: ChannelFamily) -> Result<Self, Error> {
        Self::new(
            seq,
            match family {
                ChannelFamily::I2c => 0x22,
                ChannelFamily::Spi => 0x42,
            },
        )
    }

    pub fn configure_spi(
        seq: u16,
        config: SpiConfiguration,
        info: &SpiInfo,
    ) -> Result<Self, Error> {
        if !(1..=8).contains(&info.cs_count)
            || info.max_exchange == 0
            || info.max_write == 0
            || info.max_read == 0
            || info.operation_ms == 0
            || info.min_hz == 0
            || (u16::from(config.cs_polarity_mask) >> info.cs_count) != 0
            || config.settings & 0xfc != 0
            || config.word_delay_us == 0xff
            || (info.config_features & 1 == 0 && config.cs_polarity_mask != info.cs_polarity_mask)
            || (info.config_features & 2 == 0 && config.settings & 1 != 0)
            || (info.config_features & 4 == 0 && config.settings & 2 != 0)
            || (info.config_features & 8 == 0 && config.post_transfer_delay_us != 0)
            || (info.config_features & 16 == 0 && config.word_delay_us != 0)
        {
            return Err(Error("invalid or unsupported SPI configuration"));
        }
        let bytes =
            u64::from(info.max_exchange).min(u64::from(info.max_write) + u64::from(info.max_read));
        let delay = u64::from(config.post_transfer_delay_us)
            + (bytes - 1) * u64::from(config.word_delay_us);
        if u64::from(info.operation_ms) * 1000 * u64::from(info.min_hz)
            < 8_000_000 * bytes + delay * u64::from(info.min_hz)
        {
            return Err(Error("SPI configuration exceeds timing limit"));
        }
        let mut request = Self::new(seq, 0x43)?;
        request.payload = [
            config.cs_polarity_mask,
            config.settings,
            config.post_transfer_delay_us as u8,
            (config.post_transfer_delay_us >> 8) as u8,
            config.word_delay_us,
        ];
        request.length = 5;
        Ok(request)
    }

    pub fn encode(&self, output: &mut [u8]) -> Result<usize, Error> {
        let length = 10 + self.length;
        if output.len() < length {
            return Err(Error("request buffer is too small"));
        }
        output[..length].fill(0);
        output[..2].copy_from_slice(&self.seq.to_le_bytes());
        output[2] = self.command;
        output[10..length].copy_from_slice(&self.payload[..self.length]);
        Ok(length)
    }

    pub fn parse_response(&self, message: &[u8]) -> Result<ControlResult, Error> {
        if message.len() < 10
            || u16le(message, 0) != self.seq
            || message[2] != self.command
            || u16le(message, 4) != 0
            || u16le(message, 6) != 0
            || u16le(message, 8) != 0
        {
            return Err(Error("invalid control response header"));
        }
        let status = message[3];
        let allowed = matches!(status, 0 | 1 | 8 | 9 | 0x0a | 0x13..=0x15)
            || (status == 4 && matches!(self.command, 0x21 | 0x43))
            || (status == 5 && matches!(self.command, 0x21 | 0x41 | 0x43))
            || (status == 6 && self.command == 0x43);
        if !allowed || message.len() != 10 + if status == 0 { self.length } else { 0 } {
            return Err(Error("invalid control response status or length"));
        }
        if status != 0 {
            return Ok(ControlResult {
                status,
                clock_hz: None,
            });
        }
        if self.command == 0x43 && message[10..] != self.payload[..self.length] {
            return Err(Error("SPI configuration response differs from request"));
        }
        let clock_hz = if matches!(self.command, 0x21 | 0x41) {
            let committed = u32le(message, 10);
            if self.command == 0x21 && committed != self.requested_hz {
                return Err(Error("I2C clock response differs from request"));
            }
            if let Some((min, max, previous)) = self.spi_clocks
                && (committed < min
                    || committed > self.requested_hz.min(max)
                    || (self.requested_hz >= max && committed != max)
                    || (previous <= self.requested_hz && committed < previous))
            {
                return Err(Error("invalid SPI clock response"));
            }
            Some(committed)
        } else {
            None
        };
        Ok(ControlResult { status, clock_hz })
    }
}
