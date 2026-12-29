// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

//! Explicit, opt-in I²C read using Linux usbfs. This is not a general CLI.
#[cfg(target_os = "linux")]
fn main() -> Result<(), Box<dyn std::error::Error>> {
    use openhidbus_host::TrackedSession;
    use std::{env, io, path::Path};

    fn number(text: &str) -> Result<u16, std::num::ParseIntError> {
        match text.strip_prefix("0x") {
            Some(hex) => u16::from_str_radix(hex, 16),
            None => text.parse(),
        }
    }

    let args: Vec<_> = env::args().skip(1).collect();
    if args.len() != 8 || args[7] != "--accept-unverified-history" {
        return Err(io::Error::new(io::ErrorKind::InvalidInput,
            "usage: usb_i2c_read USB_PATH INTERFACE CHANNEL ADDRESS LENGTH RATE_HZ PREVIOUS_SEQ --accept-unverified-history").into());
    }
    let interface = u8::try_from(number(&args[1])?)?;
    let channel = u8::try_from(number(&args[2])?)?;
    let address = number(&args[3])?;
    let length = number(&args[4])?;
    let rate_hz = args[5].parse::<u32>()?;
    let previous_seq = number(&args[6])?;
    if channel >= 16 {
        return Err(io::Error::new(io::ErrorKind::InvalidInput, "invalid channel").into());
    }
    if !(0x08..=0x77).contains(&address) || length == 0 || !(1..=1_000_000).contains(&rate_hz) {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "invalid I2C address, length, or rate",
        )
        .into());
    }
    let session = openhidbus_hidapi::usb::open_path(Path::new(&args[0]), interface)?;
    let mut previous = [0; 32];
    previous[usize::from(channel)] = previous_seq;
    let mut session = TrackedSession::unverified(session, previous)?;
    let outcome = session
        .i2c(channel)?
        .read(address, false, length, rate_hz)?;
    if let Some(clock) = outcome.clock {
        println!("clock status: 0x{:02x}", clock.status);
    }
    let failed = if let Some(transfer) = outcome.transfer {
        println!(
            "transfer status: 0x{:02x}, write progress: {:?}",
            transfer.status, transfer.write_count
        );
        println!("read bytes: {:02x?}", transfer.read_data);
        transfer.status != 0
    } else {
        outcome.clock.is_some_and(|clock| clock.status != 0)
    };
    if let Some(error) = outcome.info_error {
        return Err(error.into());
    }
    if failed {
        return Err(io::Error::other("I2C peer reported an error").into());
    }
    Ok(())
}

#[cfg(not(target_os = "linux"))]
fn main() {
    eprintln!("This example requires Linux.");
    std::process::exit(1);
}
