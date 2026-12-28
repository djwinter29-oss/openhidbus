// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

use crate::{Error, feature, u16le, u32le};

/// An optional informational ASCII name, not an authenticated identity.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct DeviceName {
    bytes: [u8; 8],
    len: usize,
}

impl DeviceName {
    fn parse(bytes: &[u8]) -> Option<Self> {
        let len = bytes.iter().position(|&b| b == 0).unwrap_or(8);
        if bytes[len..].iter().any(|&b| b != 0)
            || bytes[..len].iter().any(|b| !(0x20..=0x7e).contains(b))
        {
            return None;
        }
        Some(Self {
            bytes: bytes.try_into().ok()?,
            len,
        })
    }

    pub fn as_str(&self) -> &str {
        core::str::from_utf8(&self.bytes[..self.len]).expect("validated ASCII")
    }
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct DeviceIdentity {
    pub session_id: u16,
    pub board_name: Option<DeviceName>,
    pub mcu_name: Option<DeviceName>,
    pub firmware_version: Option<[u8; 3]>,
    pub i2c_count: u8,
    pub spi_count: u8,
}

impl DeviceIdentity {
    pub fn parse(report: &[u8]) -> Result<Self, Error> {
        feature(report, 1)?;
        let session_id = u16le(report, 6);
        let (i2c_count, spi_count) = (report[27], report[28]);
        if &report[1..5] != b"OHB1"
            || report[5] != 1
            || session_id == 0
            || i2c_count > 16
            || spi_count > 16
            || i2c_count + spi_count == 0
            || report[29..].iter().any(|&b| b != 0)
        {
            return Err(Error("invalid Device Identity"));
        }
        let version: [u8; 3] = report[24..27].try_into().unwrap();
        Ok(Self {
            session_id,
            board_name: DeviceName::parse(&report[8..16]),
            mcu_name: DeviceName::parse(&report[16..24]),
            firmware_version: (version != [0; 3]).then_some(version),
            i2c_count,
            spi_count,
        })
    }

    pub fn i2c_info_id(&self, channel: u8) -> Result<u8, Error> {
        channel_id(channel, self.i2c_count, 0x20)
    }

    pub fn spi_info_id(&self, channel: u8) -> Result<u8, Error> {
        channel_id(channel, self.spi_count, 0x40)
    }
}

fn channel_id(channel: u8, count: u8, base: u8) -> Result<u8, Error> {
    if channel >= count || channel >= 16 {
        return Err(Error("channel is not advertised"));
    }
    Ok(base + channel * 2)
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum SystemStatus {
    Ready,
    Rebooting,
}

impl SystemStatus {
    pub fn parse(report: &[u8]) -> Result<Self, Error> {
        feature(report, 2)?;
        if report[2..].iter().any(|&b| b != 0) {
            return Err(Error("invalid System Reset status padding"));
        }
        match report[1] {
            0 => Ok(Self::Ready),
            1 => Ok(Self::Rebooting),
            _ => Err(Error("invalid System Reset status")),
        }
    }
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct I2cInfo {
    pub channel: u8,
    pub state: u8,
    pub features: u8,
    pub session_id: u16,
    pub max_message_size: u16,
    pub clock_hz: u32,
    pub max_write: u16,
    pub max_read: u16,
    pub stretch_ms: u16,
    pub operation_ms: u16,
    pub counter_controls: u16,
    pub counter_faults: u16,
    pub counter_transactions: u32,
    pub counter_tx_bytes: u32,
    pub counter_rx_bytes: u32,
    pub counter_discards: u16,
}

impl I2cInfo {
    pub fn parse(report: &[u8], channel: u8) -> Result<Self, Error> {
        if channel > 15 {
            return Err(Error("invalid channel"));
        }
        feature(report, 0x20 + channel * 2)?;
        let (state, features) = (report[1], report[2]);
        let (session, maximum) = (u16le(report, 4), u16le(report, 6));
        let (clock, write, read) = (u32le(report, 8), u16le(report, 12), u16le(report, 14));
        let (stretch, operation) = (u16le(report, 16), u16le(report, 18));
        if state > 3
            || features & 0xe0 != 0
            || report[3] != 1
            || report[38..].iter().any(|&b| b != 0)
            || session == 0
            || operation == 0
            || !(14..=1022).contains(&maximum)
            || write == 0
            || write > maximum - 10
            || read == 0
            || read > maximum - 10
            || (features & 8 != 0 && read < 2)
            || stretch > operation
            || !(1..=1_000_000).contains(&clock)
        {
            return Err(Error("invalid I2C INFO fields or limits"));
        }
        let ten = features & 1 != 0;
        let (wa, ra) = if ten { (2u64, 3u64) } else { (1, 1) };
        let (write64, read64) = (u64::from(write), u64::from(read));
        let mut cost = (9 * (write64 + wa) + 2).max(9 * (read64 + ra) + if ten { 3 } else { 2 });
        if features & 2 != 0 {
            cost = cost.max(9 * (write64 + read64 + if ten { 3 } else { 2 }) + 3);
        }
        if features & 4 != 0 {
            cost = cost.max(9 * wa + 2);
        }
        if features & 16 != 0 {
            cost = cost.max(11);
        }
        if features & 8 != 0 {
            let counted = read64.min(256);
            cost = cost.max(9 * (counted + ra) + if ten { 3 } else { 2 });
            if features & 2 != 0 {
                cost = cost.max(9 * (write64 + counted + if ten { 3 } else { 2 }) + 3);
            }
        }
        if u64::from(operation) * u64::from(clock) < 1000 * cost {
            return Err(Error("impossible I2C timing budget"));
        }
        Ok(Self {
            channel,
            state,
            features,
            session_id: session,
            max_message_size: maximum,
            clock_hz: clock,
            max_write: write,
            max_read: read,
            stretch_ms: stretch,
            operation_ms: operation,
            counter_controls: u16le(report, 20),
            counter_faults: u16le(report, 22),
            counter_transactions: u32le(report, 24),
            counter_tx_bytes: u32le(report, 28),
            counter_rx_bytes: u32le(report, 32),
            counter_discards: u16le(report, 36),
        })
    }
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct SpiInfo {
    pub channel: u8,
    pub state: u8,
    pub features: u8,
    pub config_features: u8,
    pub session_id: u16,
    pub max_message_size: u16,
    pub clock_hz: u32,
    pub min_hz: u32,
    pub max_hz: u32,
    pub max_write: u16,
    pub max_read: u16,
    pub max_exchange: u16,
    pub operation_ms: u16,
    pub cs_count: u8,
    pub cs_polarity_mask: u8,
    pub settings: u8,
    pub word_delay_us: u8,
    pub post_transfer_delay_us: u16,
    pub counter_controls: u16,
    pub counter_transactions: u32,
    pub counter_tx_bytes: u32,
    pub counter_rx_bytes: u32,
    pub counter_faults: u16,
    pub counter_discards: u16,
}

impl SpiInfo {
    pub fn parse(report: &[u8], channel: u8) -> Result<Self, Error> {
        if channel > 15 {
            return Err(Error("invalid channel"));
        }
        feature(report, 0x40 + channel * 2)?;
        let (state, features, config) = (report[1], report[2], report[3]);
        let (session, maximum) = (u16le(report, 4), u16le(report, 6));
        let (clock, min, max) = (u32le(report, 8), u32le(report, 12), u32le(report, 16));
        let (write, read, exchange, operation) = (
            u16le(report, 20),
            u16le(report, 22),
            u16le(report, 24),
            u16le(report, 26),
        );
        let (cs, polarity, settings, word) = (report[28], report[29], report[30], report[31]);
        let post = u16le(report, 32);
        if state > 3
            || features & 0x0e != 0
            || features & 0xf0 == 0
            || config & 0xe0 != 0
            || settings & 0xfc != 0
            || report[52..].iter().any(|&b| b != 0)
            || session == 0
            || operation == 0
            || !(15..=1022).contains(&maximum)
            || !(1..=8).contains(&cs)
            || (u16::from(polarity) >> cs) != 0
            || (settings & 1 != 0 && config & 2 == 0)
            || (settings & 2 != 0 && config & 4 == 0)
            || (config & 8 == 0 && post != 0)
            || (config & 16 != 0 && word == 0xff)
            || (config & 16 == 0 && word != 0xff)
            || exchange == 0
            || write == 0
            || write > exchange.min(maximum - 11)
            || read == 0
            || read > exchange.min(maximum - 10)
            || min == 0
            || min > clock
            || clock > max
        {
            return Err(Error("invalid SPI INFO fields or limits"));
        }
        let bytes = u64::from(exchange).min(u64::from(write) + u64::from(read));
        let delay =
            u64::from(post) + (bytes - 1) * if config & 16 != 0 { u64::from(word) } else { 0 };
        if u64::from(operation) * 1000 * u64::from(min) < 8_000_000 * bytes + delay * u64::from(min)
        {
            return Err(Error("impossible SPI timing budget"));
        }
        Ok(Self {
            channel,
            state,
            features,
            config_features: config,
            session_id: session,
            max_message_size: maximum,
            clock_hz: clock,
            min_hz: min,
            max_hz: max,
            max_write: write,
            max_read: read,
            max_exchange: exchange,
            operation_ms: operation,
            cs_count: cs,
            cs_polarity_mask: polarity,
            settings,
            word_delay_us: word,
            post_transfer_delay_us: post,
            counter_controls: u16le(report, 34),
            counter_transactions: u32le(report, 36),
            counter_tx_bytes: u32le(report, 40),
            counter_rx_bytes: u32le(report, 44),
            counter_faults: u16le(report, 48),
            counter_discards: u16le(report, 50),
        })
    }
}
