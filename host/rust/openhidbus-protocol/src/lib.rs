// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#![no_std]

//! OHBP v1 report codecs and framing, independent of transport and allocation.

mod control;
mod feature;
mod frame;
mod transfer;

pub use control::{ChannelFamily, ControlRequest, ControlResult, SpiConfiguration};
pub use feature::{DeviceIdentity, DeviceName, I2cInfo, SpiInfo, SystemStatus};
pub use frame::{Frames, Reassembler};
pub use transfer::{I2cRead, I2cTransfer, SpiExchange, SpiOptions, TransferResult};

/// Invalid wire data or an invalid codec argument.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Error(pub &'static str);

impl core::fmt::Display for Error {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        f.write_str(self.0)
    }
}

impl core::error::Error for Error {}

fn u16le(bytes: &[u8], offset: usize) -> u16 {
    u16::from_le_bytes([bytes[offset], bytes[offset + 1]])
}

fn u32le(bytes: &[u8], offset: usize) -> u32 {
    u32::from_le_bytes(bytes[offset..offset + 4].try_into().unwrap())
}

fn feature(report: &[u8], id: u8) -> Result<(), Error> {
    if report.len() != 64 || report[0] != id {
        return Err(Error("invalid Feature report length or ID"));
    }
    Ok(())
}
