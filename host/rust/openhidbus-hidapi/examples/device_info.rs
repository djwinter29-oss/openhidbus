// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

//! Read-only example, not a replacement for the reference CLI.

#[cfg(target_os = "linux")]
fn main() -> Result<(), Box<dyn std::error::Error>> {
    use std::{ffi::CString, os::unix::ffi::OsStrExt};

    let arguments: Vec<_> = std::env::args_os().skip(1).collect();
    let path = match arguments.as_slice() {
        [] => None,
        [option, path] if option == "--device" => Some(CString::new(path.as_os_str().as_bytes())?),
        _ => return Err("usage: device_info [--device PATH]".into()),
    };
    let mut api = hidapi::HidApi::new()?;
    let candidates = openhidbus_hidapi::discover(&mut api)?;
    let candidate = openhidbus_hidapi::select(&candidates, path.as_deref())?;
    let mut session = openhidbus_hidapi::open(&api, candidate)?;
    println!("{:#?}", session.read_information()?);
    Ok(())
}

#[cfg(not(target_os = "linux"))]
fn main() {
    eprintln!("This example currently requires Linux.");
    std::process::exit(1);
}
