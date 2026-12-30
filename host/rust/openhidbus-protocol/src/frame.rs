// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

use crate::Error;

fn limits(id: u8, maximum: usize) -> Result<(), Error> {
    if id & 1 == 0
        || !((0x21..=0x3f).contains(&id) || (0x41..=0x5f).contains(&id))
        || !(14..=1022).contains(&maximum)
    {
        return Err(Error("invalid data report ID or message limit"));
    }
    Ok(())
}

/// Fragment an entire message into zero-padded 64-byte reports.
pub struct Frames<'a> {
    id: u8,
    message: &'a [u8],
    offset: usize,
}

impl<'a> Frames<'a> {
    pub fn new(id: u8, message: &'a [u8], maximum: usize) -> Result<Self, Error> {
        limits(id, maximum)?;
        if message.len() < 10 || message.len() > maximum {
            return Err(Error("invalid message length"));
        }
        Ok(Self {
            id,
            message,
            offset: 0,
        })
    }
}

impl Iterator for Frames<'_> {
    type Item = [u8; 64];
    fn next(&mut self) -> Option<Self::Item> {
        if self.offset == self.message.len() {
            return None;
        }
        let len = (self.message.len() - self.offset).min(60);
        let end = self.offset + len == self.message.len();
        let mut report = [0; 64];
        report[0] = self.id;
        report[1] = u8::from(self.offset == 0) | (u8::from(end) << 1);
        report[2] = (self.offset / 60) as u8;
        report[3] = len as u8;
        report[4..4 + len].copy_from_slice(&self.message[self.offset..self.offset + len]);
        self.offset += len;
        Some(report)
    }
}

/// Reassemble one response into caller-owned storage. A framing error is terminal.
pub struct Reassembler<'a> {
    id: u8,
    maximum: usize,
    buffer: &'a mut [u8],
    length: usize,
    next: u8,
    finished: bool,
}

impl<'a> Reassembler<'a> {
    pub fn new(id: u8, maximum: usize, buffer: &'a mut [u8]) -> Result<Self, Error> {
        limits(id, maximum)?;
        if buffer.len() < maximum {
            return Err(Error("reassembly buffer is too small"));
        }
        Ok(Self {
            id,
            maximum,
            buffer,
            length: 0,
            next: 0,
            finished: false,
        })
    }

    pub fn feed(&mut self, report: &[u8]) -> Result<Option<&[u8]>, Error> {
        if self.finished {
            return Err(Error("reassembler is no longer active"));
        }
        let result = self.consume(report);
        if result.is_err() {
            self.finished = true;
        }
        result?;
        if self.finished {
            Ok(Some(&self.buffer[..self.length]))
        } else {
            Ok(None)
        }
    }

    fn consume(&mut self, report: &[u8]) -> Result<(), Error> {
        if report.len() != 64 || report[0] != self.id {
            return Err(Error("invalid input report"));
        }
        let (flags, index, length) = (report[1], report[2], usize::from(report[3]));
        let (start, end) = (flags & 1 != 0, flags & 2 != 0);
        let total = self.length + length;
        if flags & 0xfc != 0
            || !(1..=60).contains(&length)
            || (!end && length != 60)
            || index != self.next
            || start != (index == 0)
            || total > self.maximum
            || (total == self.maximum && !end)
            || (end && total < 10)
        {
            return Err(Error("invalid response frame"));
        }
        self.buffer[self.length..total].copy_from_slice(&report[4..4 + length]);
        self.length = total;
        self.next += 1;
        self.finished = end;
        Ok(())
    }
}
