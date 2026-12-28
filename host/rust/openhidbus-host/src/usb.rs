// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

//! Validation of a selected USB interface in a configuration descriptor.
//!
//! The caller must obtain the active configuration, alternate setting and
//! speed from the opened device. Parsing these bytes does not prove that they
//! describe the device currently in use.

use openhidbus_protocol::Error;
use std::time::Duration;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum UsbSpeed {
    Full,
    High,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct UsbEndpoints {
    pub input: u8,
    pub output: u8,
    pub maximum_poll_interval: Duration,
}

/// Validate exactly one interrupt IN and OUT endpoint on the selected interface.
pub fn validate_interface(
    configuration: &[u8],
    interface: u8,
    alternate: u8,
    speed: UsbSpeed,
) -> Result<UsbEndpoints, Error> {
    if configuration.len() < 9
        || configuration[0] != 9
        || configuration[1] != 2
        || usize::from(u16::from_le_bytes([configuration[2], configuration[3]]))
            != configuration.len()
    {
        return Err(Error("invalid USB configuration descriptor"));
    }
    let mut selected = false;
    let mut matched = false;
    let mut input = None;
    let mut output = None;
    let mut maximum = Duration::ZERO;
    let mut offset = 0;
    while offset < configuration.len() {
        if configuration.len() - offset < 2 {
            return Err(Error("truncated USB descriptor"));
        }
        let length = usize::from(configuration[offset]);
        let descriptor_type = configuration[offset + 1];
        if length < 2 || length > configuration.len() - offset {
            return Err(Error("invalid USB descriptor length"));
        }
        let descriptor = &configuration[offset..offset + length];
        if descriptor_type == 4 {
            if length < 9 {
                return Err(Error("invalid USB interface descriptor"));
            }
            selected = descriptor[2] == interface && descriptor[3] == alternate;
            if selected {
                if matched || descriptor[4] != 2 || descriptor[5..8] != [3, 0, 0] {
                    return Err(Error("invalid OHBP USB interface"));
                }
                matched = true;
            }
        } else if descriptor_type == 5 && selected {
            if length < 7 {
                return Err(Error("invalid USB endpoint descriptor"));
            }
            let address = descriptor[2];
            let interval = descriptor[6];
            if address & 0x70 != 0
                || address & 0x0f == 0
                || descriptor[3] & 3 != 3
                || u16::from_le_bytes([descriptor[4], descriptor[5]]) != 64
                || match speed {
                    UsbSpeed::Full => interval != 1,
                    UsbSpeed::High => !(1..=4).contains(&interval),
                }
            {
                return Err(Error("invalid OHBP interrupt endpoint"));
            }
            let endpoint = if address & 0x80 != 0 {
                &mut input
            } else {
                &mut output
            };
            if endpoint.replace(address).is_some() {
                return Err(Error("duplicate USB endpoint direction"));
            }
            let period = match speed {
                UsbSpeed::Full => Duration::from_millis(1),
                UsbSpeed::High => Duration::from_micros(125u64 << (interval - 1)),
            };
            maximum = maximum.max(period);
        }
        offset += length;
    }
    match (matched, input, output) {
        (true, Some(input), Some(output)) => Ok(UsbEndpoints {
            input,
            output,
            maximum_poll_interval: maximum,
        }),
        _ => Err(Error("missing OHBP interrupt endpoints")),
    }
}
