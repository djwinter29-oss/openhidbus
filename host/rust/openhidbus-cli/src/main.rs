// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

//! Read-only Rust frontend. Bus commands are not implemented.

#[cfg(target_os = "linux")]
mod linux {
    use openhidbus_host::AdapterInformation;
    use std::{
        ffi::{CStr, CString, OsString},
        fmt::Write as _,
        io::{self, Write},
        os::unix::ffi::OsStrExt,
    };

    const HELP: &str = "Usage: ohbp device list\n       ohbp device info [--device PATH]\n\nRead-only commands; bus operations are not implemented.\n";

    #[derive(Debug, PartialEq, Eq)]
    enum Command {
        Help,
        List,
        Info(Option<CString>),
    }

    fn parse(args: &[OsString]) -> Result<Command, &'static str> {
        match args {
            [help] if help == "-h" || help == "--help" => Ok(Command::Help),
            [device, help] if device == "device" && (help == "-h" || help == "--help") => {
                Ok(Command::Help)
            }
            [device, command, help]
                if device == "device"
                    && (command == "list" || command == "info")
                    && (help == "-h" || help == "--help") =>
            {
                Ok(Command::Help)
            }
            [device, command] if device == "device" && command == "list" => Ok(Command::List),
            [device, command] if device == "device" && command == "info" => Ok(Command::Info(None)),
            [device, command, option, path]
                if device == "device" && command == "info" && option == "--device" =>
            {
                if path.to_str().is_none() {
                    return Err("device path cannot be represented as UTF-8");
                }
                let path = CString::new(path.as_os_str().as_bytes())
                    .map_err(|_| "device path contains a zero byte")?;
                Ok(Command::Info(Some(path)))
            }
            _ => Err("invalid command or options"),
        }
    }

    fn json_path(path: &[u8]) -> io::Result<String> {
        let text = std::str::from_utf8(path).map_err(|_| {
            io::Error::new(
                io::ErrorKind::InvalidData,
                "candidate path is not representable as UTF-8",
            )
        })?;
        let mut result = String::from("\"");
        for ch in text.chars() {
            match ch {
                '"' => result.push_str("\\\""),
                '\\' => result.push_str("\\\\"),
                '\u{20}'..='\u{7e}' => result.push(ch),
                _ => {
                    let mut units = [0; 2];
                    for unit in ch.encode_utf16(&mut units) {
                        write!(result, "\\u{unit:04x}").expect("writing to a String cannot fail");
                    }
                }
            }
        }
        result.push('"');
        Ok(result)
    }

    fn print_information(
        mut output: impl Write,
        path: &str,
        info: &AdapterInformation,
    ) -> io::Result<()> {
        writeln!(output, "path: {path}")?;
        writeln!(output, "session: {}", info.identity.session_id)?;
        for (label, name) in [
            ("board", info.identity.board_name),
            ("controller", info.identity.mcu_name),
        ] {
            match name {
                Some(name) => {
                    writeln!(output, "{label}: {}", json_path(name.as_str().as_bytes())?)?
                }
                None => writeln!(output, "{label}: unavailable")?,
            }
        }
        match info.identity.firmware_version {
            Some([major, minor, patch]) => writeln!(output, "firmware: {major}.{minor}.{patch}")?,
            None => writeln!(output, "firmware: unavailable")?,
        }
        writeln!(output, "I2C channels: {}", info.identity.i2c_count)?;
        writeln!(output, "SPI channels: {}", info.identity.spi_count)?;
        writeln!(output, "system status: {:?}", info.system_status)?;
        for (index, result) in info.i2c.iter().enumerate() {
            match result {
                Ok(channel) => writeln!(output, "I2C {index}: {channel:?}")?,
                Err(error) => writeln!(output, "I2C {index}: unavailable ({error})")?,
            }
        }
        for (index, result) in info.spi.iter().enumerate() {
            match result {
                Ok(channel) => writeln!(output, "SPI {index}: {channel:?}")?,
                Err(error) => writeln!(output, "SPI {index}: unavailable ({error})")?,
            }
        }
        Ok(())
    }

    fn print_paths<'a>(
        mut output: impl Write,
        paths: impl Iterator<Item = &'a CStr>,
    ) -> io::Result<()> {
        let paths = paths
            .map(|path| json_path(path.to_bytes()))
            .collect::<Result<Vec<_>, _>>()?;
        for path in paths {
            writeln!(output, "{path}")?;
        }
        Ok(())
    }

    fn run(command: Command, mut output: impl Write) -> Result<(), Box<dyn std::error::Error>> {
        if command == Command::Help {
            output.write_all(HELP.as_bytes())?;
            return Ok(());
        }
        let mut api = hidapi::HidApi::new()?;
        let candidates = openhidbus_hidapi::discover(&mut api)?;
        match command {
            Command::List => {
                print_paths(
                    &mut output,
                    candidates.iter().map(|candidate| candidate.path()),
                )?;
            }
            Command::Info(path) => {
                let candidate = openhidbus_hidapi::select(&candidates, path.as_deref())?;
                let path = json_path(candidate.path().to_bytes())?;
                let mut session = openhidbus_hidapi::open(&api, candidate)?;
                let info = session.read_information()?;
                print_information(&mut output, &path, &info)?;
            }
            Command::Help => unreachable!(),
        }
        Ok(())
    }

    pub fn main() {
        let args = std::env::args_os().skip(1).collect::<Vec<_>>();
        let command = match parse(&args) {
            Ok(command) => command,
            Err(error) => {
                eprintln!("ohbp: {error}\n{HELP}");
                std::process::exit(2);
            }
        };
        let output = io::stdout().lock();
        if let Err(error) = run(command, output) {
            let message = json_path(error.to_string().as_bytes())
                .expect("Rust error messages are valid UTF-8");
            eprintln!("ohbp: {message}");
            std::process::exit(1);
        }
    }

    #[cfg(test)]
    mod tests {
        use super::*;
        use std::{ffi::OsString, os::unix::ffi::OsStringExt};

        fn args(values: &[&str]) -> Vec<OsString> {
            values.iter().map(OsString::from).collect()
        }

        #[test]
        fn command_parsing_is_explicit_and_never_opens_for_help_or_errors() {
            assert_eq!(parse(&args(&["--help"])).unwrap(), Command::Help);
            assert_eq!(parse(&args(&["device", "list"])).unwrap(), Command::List);
            assert_eq!(
                parse(&args(&["device", "info"])).unwrap(),
                Command::Info(None)
            );
            assert_eq!(
                parse(&args(&["device", "info", "--device", "/dev/a b"])).unwrap(),
                Command::Info(Some(CString::new("/dev/a b").unwrap()))
            );
            assert_eq!(
                parse(&args(&["device", "info", "--device", "path:1234"])).unwrap(),
                Command::Info(Some(CString::new("path:1234").unwrap()))
            );
            assert!(parse(&args(&["device", "list", "--device", "/dev/a"])).is_err());
            assert!(parse(&args(&["i2cdetect", "-y", "0"])).is_err());
            assert!(
                parse(&[
                    OsString::from("device"),
                    OsString::from("info"),
                    OsString::from("--device"),
                    OsString::from_vec(vec![0xff]),
                ])
                .is_err()
            );
        }

        #[test]
        fn paths_are_json_escaped_and_unrepresentable_bytes_are_rejected() {
            assert_eq!(json_path(b"a \"\\\x1b").unwrap(), "\"a \\\"\\\\\\u001b\"");
            assert_eq!(
                json_path("a\u{00e9}\u{1f600}".as_bytes()).unwrap(),
                "\"a\\u00e9\\ud83d\\ude00\""
            );
            assert!(json_path(&[0xff]).is_err());
        }

        #[test]
        fn path_listing_fails_without_emitting_unrepresentable_bytes() {
            let good = CString::new("one\x1b").unwrap();
            let bad = CString::new(vec![0xff]).unwrap();
            let mut output = Vec::new();
            assert!(
                print_paths(&mut output, [good.as_c_str(), bad.as_c_str()].into_iter()).is_err()
            );
            assert!(output.is_empty());
            print_paths(&mut output, [good.as_c_str()].into_iter()).unwrap();
            assert_eq!(output, b"\"one\\u001b\"\n");
        }

        #[test]
        fn information_reports_unavailable_channels_without_hiding_them() {
            let info = AdapterInformation {
                identity: openhidbus_protocol::DeviceIdentity {
                    session_id: 42,
                    board_name: None,
                    mcu_name: None,
                    firmware_version: None,
                    i2c_count: 1,
                    spi_count: 0,
                },
                i2c: vec![Err(openhidbus_protocol::Error("invalid channel INFO"))],
                spi: vec![],
                system_status: openhidbus_protocol::SystemStatus::Ready,
            };
            let mut output = Vec::new();
            print_information(&mut output, "\"/dev/example\"", &info).unwrap();
            let text = String::from_utf8(output).unwrap();
            assert!(text.contains("path: \"/dev/example\""));
            assert!(text.contains("session: 42"));
            assert!(text.contains("firmware: unavailable"));
            assert!(!text.contains("protocol:"));
            assert!(text.contains("I2C 0: unavailable (invalid channel INFO)"));

            let mut known = info;
            known.identity.firmware_version = Some([1, 2, 3]);
            let mut output = Vec::new();
            print_information(&mut output, "\"/dev/example\"", &known).unwrap();
            assert!(
                String::from_utf8(output)
                    .unwrap()
                    .contains("firmware: 1.2.3")
            );
        }
    }
}

#[cfg(target_os = "linux")]
fn main() {
    linux::main();
}

#[cfg(not(target_os = "linux"))]
fn main() {
    eprintln!("ohbp: this frontend currently requires Linux");
    std::process::exit(1);
}
