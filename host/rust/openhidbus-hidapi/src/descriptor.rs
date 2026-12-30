// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

use hidparser::{
    CollectionType, Report, ReportCollection, ReportDescriptor, ReportField,
    parse_report_descriptor,
};
use openhidbus_protocol::DeviceIdentity;
use std::{collections::BTreeMap, io};

fn invalid(message: &'static str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, message)
}

// Bound parser allocations before expanding untrusted report counts and collection paths.
fn preflight(raw: &[u8]) -> io::Result<()> {
    let mut offset = 0usize;
    let mut count = 0u32;
    let mut size = 0u32;
    let mut stack = Vec::new();
    let mut depth = 0usize;
    let mut fields = 0usize;
    while offset < raw.len() {
        let prefix = raw[offset];
        offset += 1;
        if prefix == 0xfe {
            return Err(invalid("long HID items are not supported"));
        }
        let length = match prefix & 3 {
            3 => 4,
            n => usize::from(n),
        };
        let end = offset
            .checked_add(length)
            .filter(|&end| end <= raw.len())
            .ok_or_else(|| invalid("truncated HID descriptor item"))?;
        let mut bytes = [0; 4];
        bytes[..length].copy_from_slice(&raw[offset..end]);
        let value = u32::from_le_bytes(bytes);
        offset = end;
        let (kind, tag) = ((prefix >> 2) & 3, prefix >> 4);
        if kind == 1 {
            match tag {
                7 => size = value,
                9 => count = value,
                10 => {
                    if stack.len() >= 8 {
                        return Err(invalid("HID global stack exceeds limit"));
                    }
                    stack.push((count, size));
                }
                11 => {
                    (count, size) = stack
                        .pop()
                        .ok_or_else(|| invalid("invalid HID global pop"))?;
                }
                _ => {}
            }
        } else if kind == 0 {
            match tag {
                10 => {
                    depth += 1;
                    if depth > 4 {
                        return Err(invalid("HID collection depth exceeds limit"));
                    }
                }
                12 => {
                    depth = depth
                        .checked_sub(1)
                        .ok_or_else(|| invalid("invalid HID collection end"))?;
                }
                8 | 9 | 11 => {
                    if count == 0
                        || count > 504
                        || size == 0
                        || size > 504
                        || count.checked_mul(size).is_none_or(|bits| bits > 504)
                    {
                        return Err(invalid("HID report item exceeds inspection limits"));
                    }
                    fields = fields
                        .checked_add(count as usize)
                        .ok_or_else(|| invalid("too many HID fields"))?;
                    if fields > 8192 {
                        return Err(invalid("too many HID fields"));
                    }
                }
                _ => {}
            }
        }
    }
    if depth != 0 || !stack.is_empty() {
        return Err(invalid("unbalanced HID descriptor"));
    }
    Ok(())
}

fn parse(raw: &[u8]) -> io::Result<ReportDescriptor> {
    preflight(raw)?;
    let descriptor = parse_report_descriptor(raw).map_err(|error| {
        io::Error::new(
            io::ErrorKind::InvalidData,
            format!("HID descriptor: {error:?}"),
        )
    })?;
    if !descriptor.bad_input_reports.is_empty()
        || !descriptor.bad_output_reports.is_empty()
        || !descriptor.bad_features.is_empty()
    {
        return Err(invalid("HID report descriptor contains invalid reports"));
    }
    Ok(descriptor)
}

fn is_application(collection: &ReportCollection) -> bool {
    collection.collection_type == CollectionType::Application
        && u32::from(collection.usage) == 0xff4f_4842
}

fn matches_report(report: &Report, id: u8, usage: u16, app: &ReportCollection) -> bool {
    report.report_id.map(u32::from) == Some(u32::from(id))
        && report.size_in_bits == 504
        && !report.fields.is_empty()
        && report.fields.iter().all(|field| match field {
            ReportField::Variable(field) => {
                u32::from(field.usage) == 0xff4f_0000 | u32::from(usage)
                    && field
                        .member_of
                        .first()
                        .is_some_and(|parent| parent.id == app.id)
            }
            _ => false,
        })
}

pub(crate) fn is_candidate(raw: &[u8]) -> io::Result<bool> {
    let descriptor = parse(raw)?;
    Ok(descriptor.top_level_collections().any(|app| {
        is_application(app)
            && descriptor
                .features
                .iter()
                .any(|report| matches_report(report, 1, 4, app))
    }))
}

pub(crate) fn validate(raw: &[u8], identity: &DeviceIdentity) -> io::Result<()> {
    if identity.i2c_count > 16
        || identity.spi_count > 16
        || identity.i2c_count + identity.spi_count == 0
    {
        return Err(invalid("invalid Identity channel counts"));
    }
    let descriptor = parse(raw)?;
    let mut applications = descriptor.top_level_collections();
    let app = applications
        .next()
        .ok_or_else(|| invalid("missing HID application collection"))?;
    if !is_application(app)
        || applications.next().is_some()
        || descriptor.collections.iter().any(|collection| {
            collection.id != app.id && collection.collection_type == CollectionType::Application
        })
    {
        return Err(invalid("invalid HID application collections"));
    }
    let mut expected = BTreeMap::new();
    expected.insert((2, 1), 4);
    expected.insert((2, 2), 7);
    for channel in 0..identity.i2c_count {
        expected.insert((2, 0x20 + channel * 2), 5);
        expected.insert((1, 0x21 + channel * 2), 2);
        expected.insert((0, 0x21 + channel * 2), 3);
    }
    for channel in 0..identity.spi_count {
        expected.insert((2, 0x40 + channel * 2), 6);
        expected.insert((1, 0x41 + channel * 2), 2);
        expected.insert((0, 0x41 + channel * 2), 3);
    }
    for (kind, reports) in [
        (0, &descriptor.input_reports),
        (1, &descriptor.output_reports),
        (2, &descriptor.features),
    ] {
        for report in reports {
            let id = report
                .report_id
                .map(u32::from)
                .and_then(|id| u8::try_from(id).ok())
                .ok_or_else(|| invalid("missing or invalid HID report ID"))?;
            let usage = expected
                .remove(&(kind, id))
                .ok_or_else(|| invalid("unexpected HID report"))?;
            if !matches_report(report, id, usage, app) {
                return Err(invalid("invalid HID report declaration"));
            }
        }
    }
    if !expected.is_empty() {
        return Err(invalid("missing HID report declarations"));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn decode(hex: &str) -> Vec<u8> {
        hex.as_bytes()
            .as_chunks::<2>()
            .0
            .iter()
            .map(|pair| u8::from_str_radix(std::str::from_utf8(pair).unwrap(), 16).unwrap())
            .collect()
    }

    fn descriptor() -> Vec<u8> {
        decode(concat!(
            "064fff0a4248a101150026ff00750885010904953fb102",
            "85020907953fb10285200905953fb10285210902953f9102",
            "0903953f810285400906953fb10285410902953f91020903953f8102c0",
        ))
    }

    fn identity() -> DeviceIdentity {
        DeviceIdentity {
            session_id: 42,
            board_name: None,
            mcu_name: None,
            firmware_version: None,
            i2c_count: 1,
            spi_count: 1,
        }
    }

    #[test]
    fn accepts_advertised_report_declarations() {
        let raw = descriptor();
        assert!(is_candidate(&raw).unwrap());
        validate(&raw, &identity()).unwrap();
    }

    #[test]
    fn rejects_wrong_usage_and_missing_channels() {
        let mut raw = descriptor();
        let offset = raw
            .windows(4)
            .position(|bytes| bytes == [0x85, 0x20, 0x09, 0x05])
            .unwrap();
        raw[offset + 3] = 6;
        assert!(is_candidate(&raw).unwrap());
        assert!(validate(&raw, &identity()).is_err());
        let mut changed = identity();
        changed.i2c_count = 2;
        assert!(validate(&descriptor(), &changed).is_err());
    }

    #[test]
    fn rejects_wrong_identity_report_and_fields_outside_collection() {
        let mut raw = descriptor();
        let offset = raw
            .windows(6)
            .position(|bytes| bytes == [0x85, 1, 0x09, 4, 0x95, 0x3f])
            .unwrap();
        raw[offset + 5] = 0x3e;
        assert!(!is_candidate(&raw).unwrap());
        raw.extend([0x85, 1, 0x09, 4, 0x95, 1, 0xb1, 2]);
        assert!(validate(&raw, &identity()).is_err());
    }

    #[test]
    fn accepts_the_maximum_number_of_channels() {
        let mut raw = decode("064fff0a4248a101150026ff00750885010904953fb10285020907953fb102");
        for (base, usage) in [(0x20, 5), (0x40, 6)] {
            for channel in 0..16 {
                let info = base + channel * 2;
                let data = info + 1;
                raw.extend([0x85, info, 0x09, usage, 0x95, 0x3f, 0xb1, 2]);
                raw.extend([
                    0x85, data, 0x09, 2, 0x95, 0x3f, 0x91, 2, 0x09, 3, 0x95, 0x3f, 0x81, 2,
                ]);
            }
        }
        raw.push(0xc0);
        let mut identity = identity();
        identity.i2c_count = 16;
        identity.spi_count = 16;
        assert!(is_candidate(&raw).unwrap());
        validate(&raw, &identity).unwrap();
    }

    #[test]
    fn rejects_nested_application_and_extra_report() {
        let mut raw = descriptor();
        raw.pop();
        raw.extend([0x09, 0x01, 0xa1, 0x01, 0xc0, 0xc0]);
        assert!(validate(&raw, &identity()).is_err());
        let mut raw = descriptor();
        raw.pop();
        raw.extend([0x85, 0x60, 0x09, 0x04, 0x95, 0x3f, 0xb1, 0x02, 0xc0]);
        assert!(validate(&raw, &identity()).is_err());
    }

    #[test]
    fn bounds_malformed_and_oversized_descriptors_before_parsing() {
        assert!(is_candidate(&[0x97, 0x3f, 0, 0, 0x20, 0x81, 2]).is_err());
        assert!(is_candidate(&[0x75]).is_err());
        assert!(is_candidate(&[0xc0]).is_err());
        assert!(is_candidate(&[0xfe, 0, 0]).is_err());
    }
}
