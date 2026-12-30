// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

use crate::{Error, I2cInfo, SpiInfo, u16le};

/// A successful or failed peer response, including reliable partial progress.
/// `write_count == None` represents the protocol's unknown-progress sentinel.
#[derive(Debug, Eq, PartialEq)]
pub struct TransferResult<'a> {
    pub status: u8,
    pub write_count: Option<u16>,
    pub read_data: &'a [u8],
}

fn header(output: &mut [u8], seq: u16, cmd: u8, write: u16, read: u16, target: u16) {
    output[..10].fill(0);
    output[0..2].copy_from_slice(&seq.to_le_bytes());
    output[2] = cmd;
    output[4..6].copy_from_slice(&write.to_le_bytes());
    output[6..8].copy_from_slice(&read.to_le_bytes());
    output[8..10].copy_from_slice(&target.to_le_bytes());
}

fn response(
    message: &[u8],
    seq: u16,
    cmd: u8,
    target: u16,
    read_capacity: usize,
) -> Result<(u8, u16, &[u8]), Error> {
    if message.len() < 10
        || u16le(message, 0) != seq
        || message[2] != cmd
        || u16le(message, 8) != target
    {
        return Err(Error("response does not match request"));
    }
    let read = usize::from(u16le(message, 6));
    if read > read_capacity || message.len() != 10 + read {
        return Err(Error("invalid response length or read count"));
    }
    Ok((message[3], u16le(message, 4), &message[10..]))
}

fn rejected(status: u8) -> bool {
    matches!(status, 0x01 | 0x04..=0x06 | 0x08..=0x0b)
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum I2cRead {
    Bytes(u16),
    CountPrefixed,
    Probe,
}

/// One complete I²C request and its response-correlation context.
pub struct I2cTransfer<'a> {
    seq: u16,
    target: u16,
    write: &'a [u8],
    read: I2cRead,
    capacity: u16,
    max_read: u16,
}

impl<'a> I2cTransfer<'a> {
    pub fn new(
        seq: u16,
        address: u16,
        ten_bit: bool,
        write: &'a [u8],
        read: I2cRead,
        info: &I2cInfo,
    ) -> Result<Self, Error> {
        if seq == 0
            || !(14..=1022).contains(&info.max_message_size)
            || info.max_write == 0
            || info.max_write > info.max_message_size - 10
            || info.max_read == 0
            || info.max_read > info.max_message_size - 10
            || (ten_bit && (address > 0x3ff || info.features & 1 == 0))
            || (!ten_bit && !(0x08..=0x77).contains(&address))
            || write.len() > usize::from(info.max_write)
            || write.len() > usize::from(info.max_message_size).saturating_sub(10)
        {
            return Err(Error("invalid I2C request or unsupported address"));
        }
        let capacity = match read {
            I2cRead::Bytes(length) => {
                if length > info.max_read
                    || usize::from(length) > usize::from(info.max_message_size).saturating_sub(10)
                    || (write.is_empty() && length == 0 && info.features & 4 == 0)
                {
                    return Err(Error("invalid I2C length or unsupported write probe"));
                }
                length
            }
            I2cRead::CountPrefixed => {
                if info.features & 8 == 0 || info.max_read < 2 {
                    return Err(Error("count-prefixed read is unsupported"));
                }
                info.max_read.min(256)
            }
            I2cRead::Probe => {
                if ten_bit || !write.is_empty() || info.features & 16 == 0 {
                    return Err(Error("read-direction probe is unsupported"));
                }
                0
            }
        };
        if !write.is_empty() && capacity > 0 && info.features & 2 == 0 {
            return Err(Error("combined write-read is unsupported"));
        }
        Ok(Self {
            seq,
            target: address | if ten_bit { 0x8000 } else { 0 },
            write,
            read,
            capacity,
            max_read: info.max_read,
        })
    }

    pub fn encode(&self, output: &mut [u8]) -> Result<usize, Error> {
        let len = 10 + self.write.len();
        if output.len() < len {
            return Err(Error("request buffer is too small"));
        }
        let write = if self.read == I2cRead::Probe {
            u16::MAX
        } else {
            self.write.len() as u16
        };
        let read = if self.read == I2cRead::CountPrefixed {
            u16::MAX
        } else {
            self.capacity
        };
        header(output, self.seq, 0x20, write, read, self.target);
        output[10..len].copy_from_slice(self.write);
        Ok(len)
    }

    pub fn parse_response<'b>(&self, message: &'b [u8]) -> Result<TransferResult<'b>, Error> {
        let (status, written, data) = response(
            message,
            self.seq,
            0x20,
            self.target,
            usize::from(self.capacity),
        )?;
        let requested = self.write.len();
        let execution_error = (0x10..=0x15).contains(&status);
        if !(status == 0
            || rejected(status)
            || status == 7
            || execution_error
            || (self.read == I2cRead::CountPrefixed && status == 0x16))
            || (usize::from(written) > requested
                && !(written == u16::MAX && requested > 0 && execution_error))
            || (self.read == I2cRead::Probe && (written != 0 || !data.is_empty()))
        {
            return Err(Error("invalid I2C status or progress"));
        }
        if status == 0 {
            if usize::from(written) != requested
                || if self.read == I2cRead::CountPrefixed {
                    data.len() < 2 || data[0] == 0 || data.len() != usize::from(data[0]) + 1
                } else {
                    data.len() != usize::from(self.capacity)
                }
            {
                return Err(Error("incomplete I2C success"));
            }
        } else if (rejected(status) || status == 7) && (written != 0 || !data.is_empty()) {
            return Err(Error("rejected I2C request reported progress"));
        } else if status == 0x16
            && (usize::from(written) != requested
                || data.len() != 1
                || (data[0] != 0 && usize::from(data[0]) < usize::from(self.max_read)))
        {
            return Err(Error("invalid count error"));
        } else if status == 0x10
            && (!data.is_empty()
                || !(written == 0
                    || (requested > 0 && self.capacity > 0 && usize::from(written) == requested)))
        {
            return Err(Error("invalid address NACK progress"));
        } else if status == 0x11
            && (requested == 0
                || !data.is_empty()
                || (written != u16::MAX && usize::from(written) >= requested))
        {
            return Err(Error("invalid data NACK progress"));
        }
        if self.read == I2cRead::CountPrefixed && execution_error && !data.is_empty() {
            let count = usize::from(data[0]);
            let invalid = count == 0 || count + 1 > usize::from(self.max_read);
            if if invalid {
                status != 0x15 || data.len() != 1
            } else {
                data.len() > count + 1
            } {
                return Err(Error("invalid partial count-prefixed response"));
            }
        }
        if requested > 0
            && self.capacity > 0
            && !data.is_empty()
            && usize::from(written) != requested
        {
            return Err(Error("I2C read without completed write"));
        }
        Ok(TransferResult {
            status,
            write_count: (written != u16::MAX).then_some(written),
            read_data: data,
        })
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct SpiOptions {
    pub chip_select: u8,
    pub mode: u8,
    pub lsb_first: bool,
    pub cs_high: bool,
    pub half_duplex: bool,
    pub fill: u8,
}

/// One complete SPI exchange; encoding does not establish physical safety.
pub struct SpiExchange<'a> {
    seq: u16,
    target: u16,
    options: SpiOptions,
    write: &'a [u8],
    read: u16,
}

impl<'a> SpiExchange<'a> {
    pub fn new(
        seq: u16,
        options: SpiOptions,
        write: &'a [u8],
        read: u16,
        info: &SpiInfo,
    ) -> Result<Self, Error> {
        let cs = options.chip_select;
        if seq == 0
            || !(15..=1022).contains(&info.max_message_size)
            || info.max_write == 0
            || info.max_write > info.max_message_size - 11
            || info.max_read == 0
            || info.max_read > info.max_message_size - 10
            || cs >= info.cs_count
            || cs >= 8
            || options.mode > 3
            || info.features & (0x10u8 << options.mode) == 0
            || (options.lsb_first && info.features & 1 == 0)
            || options.cs_high != (info.cs_polarity_mask & (1 << cs) != 0)
            || write.len() > usize::from(info.max_write)
            || write.len() > usize::from(info.max_message_size).saturating_sub(11)
            || read > info.max_read
            || usize::from(read) > usize::from(info.max_message_size).saturating_sub(10)
            || (write.is_empty() && read == 0)
            || (info.settings & 2 != 0 && !options.half_duplex && !write.is_empty() && read > 0)
        {
            return Err(Error("invalid or unsupported SPI exchange"));
        }
        let clocked = if options.half_duplex {
            write.len() + usize::from(read)
        } else {
            write.len().max(usize::from(read))
        };
        if clocked > usize::from(info.max_exchange) {
            return Err(Error("SPI exchange exceeds limit"));
        }
        let target = u16::from(cs)
            | (u16::from(options.mode) << 8)
            | (u16::from(options.lsb_first) << 10)
            | (u16::from(options.cs_high) << 11)
            | (u16::from(options.half_duplex) << 12);
        Ok(Self {
            seq,
            target,
            options,
            write,
            read,
        })
    }

    pub fn encode(&self, output: &mut [u8]) -> Result<usize, Error> {
        let len = 11 + self.write.len();
        if output.len() < len {
            return Err(Error("request buffer is too small"));
        }
        header(
            output,
            self.seq,
            0x40,
            self.write.len() as u16,
            self.read,
            self.target,
        );
        output[10] = self.options.fill;
        output[11..len].copy_from_slice(self.write);
        Ok(len)
    }

    pub fn parse_response<'b>(&self, message: &'b [u8]) -> Result<TransferResult<'b>, Error> {
        let (status, written, data) =
            response(message, self.seq, 0x40, self.target, usize::from(self.read))?;
        let requested = self.write.len();
        if !(status == 0 || rejected(status) || (0x13..=0x15).contains(&status)) {
            return Err(Error("invalid SPI status"));
        }
        if status == 0 {
            if usize::from(written) != requested || data.len() != usize::from(self.read) {
                return Err(Error("incomplete SPI success"));
            }
        } else if rejected(status) {
            if written != 0 || !data.is_empty() {
                return Err(Error("rejected SPI request reported progress"));
            }
        } else if (requested == 0 && written != 0)
            || (written != u16::MAX && usize::from(written) > requested)
            || (self.options.half_duplex
                && requested > 0
                && !data.is_empty()
                && usize::from(written) != requested)
            || (!self.options.half_duplex
                && written != u16::MAX
                && usize::from(written) < requested.min(data.len()))
        {
            return Err(Error("invalid SPI progress"));
        }
        Ok(TransferResult {
            status,
            write_count: (written != u16::MAX).then_some(written),
            read_data: data,
        })
    }
}
