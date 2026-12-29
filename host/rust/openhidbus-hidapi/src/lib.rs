// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

//! Read-only HIDAPI discovery and Feature access.
//!
//! HIDAPI discovery remains read-only. Linux also has an explicit-path
//! interrupt USB transport in [`usb`].

mod descriptor;
#[cfg(target_os = "linux")]
pub mod usb;

use hidapi::{BusType, HidApi, HidDevice, MAX_REPORT_DESCRIPTOR_SIZE};
use openhidbus_host::{FeatureReader, HostSession};
use openhidbus_protocol::DeviceIdentity;
use std::{
    ffi::{CStr, CString},
    io,
};

/// One enumerated path and the descriptor observed at discovery time.
pub struct Candidate {
    path: CString,
    descriptor: Vec<u8>,
}

impl Candidate {
    pub fn path(&self) -> &CStr {
        &self.path
    }
}

fn hid_error(error: hidapi::HidError) -> io::Error {
    io::Error::other(error)
}

fn report_descriptor(device: &HidDevice) -> io::Result<Vec<u8>> {
    let mut buffer = vec![0; MAX_REPORT_DESCRIPTOR_SIZE];
    let length = device
        .get_report_descriptor(&mut buffer)
        .map_err(hid_error)?;
    if length == 0 || length >= buffer.len() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "empty or potentially truncated HID report descriptor",
        ));
    }
    buffer.truncate(length);
    Ok(buffer)
}

/// Enumerate candidates. A device that cannot be inspected makes the result
/// incomplete and is reported as an error rather than silently omitted.
pub fn discover(api: &mut HidApi) -> io::Result<Vec<Candidate>> {
    if !cfg!(target_os = "linux") {
        return Err(io::Error::new(
            io::ErrorKind::Unsupported,
            "HID discovery is only implemented for Linux",
        ));
    }
    api.refresh_devices().map_err(hid_error)?;
    let mut candidates = Vec::new();
    for info in api.device_list() {
        let path = info.path();
        if path.to_bytes().is_empty() {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "HID device has no path",
            ));
        }
        let device = api.open_path(path).map_err(hid_error)?;
        let raw = report_descriptor(&device)?;
        if descriptor::is_candidate(&raw)? {
            match info.bus_type() {
                BusType::Usb => candidates.push(Candidate {
                    path: path.to_owned(),
                    descriptor: raw,
                }),
                BusType::Unknown => {
                    return Err(io::Error::new(
                        io::ErrorKind::InvalidData,
                        "candidate HID bus type is unknown",
                    ));
                }
                _ => {}
            }
        }
    }
    Ok(candidates)
}

/// Select exactly one candidate, requiring a literal path when ambiguous.
pub fn select<'a>(candidates: &'a [Candidate], path: Option<&CStr>) -> io::Result<&'a Candidate> {
    let mut selected = candidates
        .iter()
        .filter(|candidate| path.is_none_or(|path| path == candidate.path()));
    match (selected.next(), selected.next()) {
        (Some(candidate), None) => Ok(candidate),
        _ => Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "select exactly one OHBP interface; specify its path when multiple candidates exist",
        )),
    }
}

/// Open the exact enumerated path and revalidate the opened report descriptor.
/// The caller must prevent competing interface access.
pub fn open(
    api: &HidApi,
    candidate: &Candidate,
) -> Result<HostSession<HidFeatureReader>, openhidbus_host::Error> {
    let device = api.open_path(&candidate.path).map_err(hid_error)?;
    let raw = report_descriptor(&device)?;
    let info = device.get_device_info().map_err(hid_error)?;
    if !matches!(info.bus_type(), BusType::Usb)
        || raw != candidate.descriptor
        || !descriptor::is_candidate(&raw)?
    {
        return Err(
            io::Error::new(io::ErrorKind::InvalidData, "selected HID interface changed").into(),
        );
    }
    HostSession::open(HidFeatureReader {
        device,
        descriptor: raw,
    })
}

/// A counted Feature reader for the opened HID interface.
pub struct HidFeatureReader {
    device: HidDevice,
    descriptor: Vec<u8>,
}

impl FeatureReader for HidFeatureReader {
    fn read_feature(&mut self, report_id: u8) -> io::Result<Vec<u8>> {
        read_counted(report_id, |report| {
            self.device.get_feature_report(report).map_err(hid_error)
        })
    }

    fn validate_reports(&mut self, identity: &DeviceIdentity) -> io::Result<()> {
        descriptor::validate(&self.descriptor, identity)
    }
}

fn read_counted(
    report_id: u8,
    get_feature: impl FnOnce(&mut [u8]) -> io::Result<usize>,
) -> io::Result<Vec<u8>> {
    let mut report = vec![0; 64];
    report[0] = report_id;
    let length = get_feature(&mut report)?;
    if length > report.len() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "HIDAPI Feature length exceeds the receive buffer",
        ));
    }
    report.truncate(length);
    Ok(report)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn selection_requires_one_exact_path() {
        let one = Candidate {
            path: CString::new("/dev/one").unwrap(),
            descriptor: vec![],
        };
        let two = Candidate {
            path: CString::new("/dev/two").unwrap(),
            descriptor: vec![],
        };
        let candidates = [one, two];
        assert!(select(&candidates, None).is_err());
        assert_eq!(
            select(&candidates, Some(c"/dev/two")).unwrap().path(),
            c"/dev/two"
        );
        assert!(select(&candidates, Some(c"/dev/missing")).is_err());
        assert_eq!(select(&candidates[..1], None).unwrap().path(), c"/dev/one");
        assert!(select(&[], None).is_err());
    }

    #[test]
    fn feature_read_preserves_errors_and_counts_unvalidated_bytes() {
        let result = read_counted(0x20, |report| {
            assert_eq!(report[0], 0x20);
            report[1] = 7;
            Ok(64)
        })
        .unwrap();
        assert_eq!(result[1], 7);
        assert_eq!(read_counted(1, |_| Ok(63)).unwrap().len(), 63);
        assert_eq!(
            read_counted(1, |report| {
                report[0] = 2;
                Ok(64)
            })
            .unwrap()[0],
            2
        );
        assert!(read_counted(1, |_| Ok(65)).is_err());
        assert_eq!(
            read_counted(1, |_| Err(io::Error::other("read failed")))
                .unwrap_err()
                .to_string(),
            "read failed"
        );
    }
}
