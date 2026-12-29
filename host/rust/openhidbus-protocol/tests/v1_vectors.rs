// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

use openhidbus_protocol::{
    ChannelFamily, ControlRequest, DeviceIdentity, Frames, I2cInfo, I2cRead, I2cTransfer,
    Reassembler, SpiConfiguration, SpiExchange, SpiInfo, SpiOptions, SystemStatus,
};

const VECTORS: &str = include_str!("../../../python/tests/vectors/ohbp-v1-identity-info.json");

fn report(name: &str) -> Vec<u8> {
    let start = VECTORS.find(&format!("\"{name}\": {{")).unwrap();
    let field = &VECTORS[start..];
    let start = field.find("\"report\": \"").unwrap() + "\"report\": \"".len();
    let hex = &field[start..start + field[start..].find('"').unwrap()];
    let (pairs, remainder) = hex.as_bytes().as_chunks::<2>();
    assert!(remainder.is_empty());
    pairs
        .iter()
        .map(|pair| u8::from_str_radix(std::str::from_utf8(pair).unwrap(), 16).unwrap())
        .collect()
}

#[test]
fn feature_vectors_decode_with_checked_channel_ids() {
    let identity = DeviceIdentity::parse(&report("identity")).unwrap();
    assert_eq!(identity.session_id, 42);
    assert_eq!(identity.board_name.unwrap().as_str(), "BOARD123");
    assert_eq!(identity.mcu_name.unwrap().as_str(), "MCU00000");
    assert_eq!(identity.firmware_version, Some([1, 2, 3]));
    assert_eq!((identity.i2c_count, identity.spi_count), (2, 1));
    assert_eq!(identity.i2c_info_id(1).unwrap(), 0x22);
    assert!(identity.spi_info_id(1).is_err());
    let i2c = I2cInfo::parse(&report("i2c_info"), 0).unwrap();
    assert_eq!(
        (i2c.session_id, i2c.max_message_size, i2c.clock_hz),
        (42, 42, 100_000)
    );
    let spi = SpiInfo::parse(&report("spi_info"), 0).unwrap();
    assert_eq!(
        (spi.session_id, spi.max_message_size, spi.cs_polarity_mask),
        (42, 64, 2)
    );
}

#[test]
fn invalid_reports_are_rejected_without_panics() {
    let mut identity = report("identity");
    assert!(DeviceIdentity::parse(&identity[..63]).is_err());
    identity[63] = 1;
    assert!(DeviceIdentity::parse(&identity).is_err());
    let mut i2c = report("i2c_info");
    i2c[18..20].copy_from_slice(&1u16.to_le_bytes());
    assert!(I2cInfo::parse(&i2c, 0).is_err());
    let mut spi = report("spi_info");
    spi[28] = 9;
    assert!(SpiInfo::parse(&spi, 0).is_err());
    assert!(SpiInfo::parse(&spi, 16).is_err());
    let mut status = [0; 64];
    status[0] = 2;
    assert_eq!(SystemStatus::parse(&status).unwrap(), SystemStatus::Ready);
    status[63] = 1;
    assert!(SystemStatus::parse(&status).is_err());
}

#[test]
fn fragmentation_uses_full_frames_and_reassembles_at_boundaries() {
    for len in [10, 60, 61, 120, 121, 1022] {
        let message: Vec<u8> = (0..len).map(|i| (i % 251) as u8).collect();
        let frames: Vec<_> = Frames::new(0x21, &message, 1022).unwrap().collect();
        if len == 60 {
            assert_eq!(frames.len(), 1);
            assert_eq!(&frames[0][..4], &[0x21, 3, 0, 60]);
        } else if len == 61 {
            assert_eq!(frames.len(), 2);
            assert_eq!(&frames[0][..4], &[0x21, 1, 0, 60]);
            assert_eq!(&frames[1][..4], &[0x21, 2, 1, 1]);
        }
        let mut storage = [0; 1022];
        let mut reassembler = Reassembler::new(0x21, 1022, &mut storage).unwrap();
        for (index, frame) in frames.iter().enumerate() {
            assert!(frame[4 + usize::from(frame[3])..].iter().all(|&b| b == 0));
            let result = reassembler.feed(frame).unwrap();
            if index + 1 == frames.len() {
                assert_eq!(result.unwrap(), message);
            } else {
                assert!(result.is_none());
            }
        }
        assert!(reassembler.feed(&frames[0]).is_err());
    }
}

#[test]
fn receiver_ignores_nonzero_frame_padding() {
    let message = [7; 11];
    let mut frame = Frames::new(0x21, &message, 64).unwrap().next().unwrap();
    frame[63] = 0x7f;
    let mut storage = [0; 64];
    let mut receiver = Reassembler::new(0x21, 64, &mut storage).unwrap();
    assert_eq!(receiver.feed(&frame).unwrap().unwrap(), &message);
}

#[test]
fn malformed_and_interrupted_frames_fail_terminally() {
    let message = [7; 61];
    let frames: Vec<_> = Frames::new(0x21, &message, 100).unwrap().collect();
    let mut storage = [0; 100];
    let mut receiver = Reassembler::new(0x21, 100, &mut storage).unwrap();
    assert!(receiver.feed(&frames[0]).unwrap().is_none());
    assert!(receiver.feed(&frames[0]).is_err());
    assert!(receiver.feed(&frames[1]).is_err());
    let mut short_buffer = [0; 99];
    assert!(Reassembler::new(0x21, 100, &mut short_buffer).is_err());
    assert!(Frames::new(0x20, &message, 100).is_err());
}

fn vector_bytes(section: &str, name: &str, field_name: &str) -> Vec<u8> {
    let vectors = include_str!("../../../python/tests/vectors/ohbp-v1-transfer.json");
    let section = &vectors[vectors.find(&format!("\"{section}\": [")).unwrap()..];
    let entry = &section[section.find(&format!("\"name\": \"{name}\"")).unwrap()..];
    let start = entry.find(&format!("\"{field_name}\": \"")).unwrap() + field_name.len() + 5;
    let hex = &entry[start..start + entry[start..].find('"').unwrap()];
    let (pairs, remainder) = hex.as_bytes().as_chunks::<2>();
    assert!(remainder.is_empty());
    pairs
        .iter()
        .map(|pair| u8::from_str_radix(std::str::from_utf8(pair).unwrap(), 16).unwrap())
        .collect()
}

#[test]
fn i2c_shared_transfer_vectors_preserve_progress_and_sentinels() {
    let mut info = I2cInfo::parse(&report("i2c_info"), 0).unwrap();
    info.max_read = 8;
    let combined =
        I2cTransfer::new(0x1234, 0x50, false, &[0xaa, 0xbb], I2cRead::Bytes(2), &info).unwrap();
    let counted = I2cTransfer::new(1, 0x50, false, &[0x10], I2cRead::CountPrefixed, &info).unwrap();
    let probe = I2cTransfer::new(7, 0x50, false, &[], I2cRead::Probe, &info).unwrap();
    for (name, transfer) in [
        ("combined-write-read", &combined),
        ("count-prefixed-read", &counted),
        ("read-direction-probe", &probe),
    ] {
        let mut encoded = [0; 32];
        let size = transfer.encode(&mut encoded).unwrap();
        assert_eq!(&encoded[..size], vector_bytes("i2c", name, "request"));
        let raw = vector_bytes("i2c", name, "response");
        assert_eq!(transfer.parse_response(&raw).unwrap().status, 0);
    }
    let raw = vector_bytes("i2c", "count-prefixed-internal-invalid-count", "response");
    let result = counted.parse_response(&raw).unwrap();
    assert_eq!(
        (result.status, result.write_count, result.read_data),
        (0x15, Some(1), &[0][..])
    );
    for name in [
        "reserved-status",
        "mismatched-sequence",
        "short-success",
        "read-count-exceeds-request",
    ] {
        let raw = vector_bytes("invalid_responses", name, "response");
        assert!(combined.parse_response(&raw).is_err(), "{name}");
    }
    for name in [
        "invalid-count-internal-with-data",
        "invalid-count-non-internal",
    ] {
        let raw = vector_bytes("invalid_responses", name, "response");
        assert!(counted.parse_response(&raw).is_err(), "{name}");
    }
}

#[test]
fn spi_shared_vectors_check_duplex_progress() {
    let mut info = SpiInfo::parse(&report("spi_info"), 0).unwrap();
    info.features = 0xf1;
    info.settings = 0;
    let options = SpiOptions {
        chip_select: 1,
        mode: 3,
        lsb_first: true,
        cs_high: true,
        half_duplex: false,
        fill: 0,
    };
    let exchange = SpiExchange::new(0x1234, options, &[0x9f], 2, &info).unwrap();
    let mut encoded = [0; 32];
    let size = exchange.encode(&mut encoded).unwrap();
    assert_eq!(
        &encoded[..size],
        vector_bytes("spi", "full-duplex", "request")
    );
    let raw = vector_bytes("spi", "full-duplex", "response");
    assert_eq!(exchange.parse_response(&raw).unwrap().read_data, &[1, 2]);
    let raw = vector_bytes("spi", "full-duplex-unknown-write-progress", "response");
    assert_eq!(exchange.parse_response(&raw).unwrap().write_count, None);
    let raw = vector_bytes(
        "invalid_responses",
        "inconsistent-full-duplex-progress",
        "response",
    );
    assert!(exchange.parse_response(&raw).is_err());
    assert!(
        SpiExchange::new(
            0x1234,
            SpiOptions {
                cs_high: false,
                ..options
            },
            &[0x9f],
            2,
            &info
        )
        .is_err()
    );
}

#[test]
fn controls_validate_echo_rates_and_busy_status() {
    let mut buffer = [0; 20];
    let clock = ControlRequest::i2c_clock(0x1234, 100_000).unwrap();
    let len = clock.encode(&mut buffer).unwrap();
    assert_eq!(
        &buffer[..len],
        &[0x34, 0x12, 0x21, 0, 0, 0, 0, 0, 0, 0, 0xa0, 0x86, 1, 0]
    );
    assert_eq!(
        clock.parse_response(&buffer[..len]).unwrap().clock_hz,
        Some(100_000)
    );
    buffer[10] ^= 1;
    assert!(clock.parse_response(&buffer[..len]).is_err());
    let reset = ControlRequest::reset(3, ChannelFamily::I2c).unwrap();
    let len = reset.encode(&mut buffer).unwrap();
    buffer[3] = 9;
    assert_eq!(reset.parse_response(&buffer[..len]).unwrap().status, 9);
    let info = SpiInfo::parse(&report("spi_info"), 0).unwrap();
    let config = SpiConfiguration {
        cs_polarity_mask: 2,
        settings: 0,
        post_transfer_delay_us: 10,
        word_delay_us: 5,
    };
    let command = ControlRequest::configure_spi(9, config, &info).unwrap();
    let len = command.encode(&mut buffer).unwrap();
    assert_eq!(&buffer[10..len], &[2, 0, 10, 0, 5]);
    assert!(command.parse_response(&buffer[..len]).is_ok());
    buffer[10] ^= 1;
    assert!(command.parse_response(&buffer[..len]).is_err());
    let spi_clock = ControlRequest::spi_clock(1, 2_000_000, &info).unwrap();
    let len = spi_clock.encode(&mut buffer).unwrap();
    assert_eq!(
        spi_clock.parse_response(&buffer[..len]).unwrap().clock_hz,
        Some(2_000_000)
    );
    buffer[10..14].copy_from_slice(&1_000_000u32.to_le_bytes());
    assert!(spi_clock.parse_response(&buffer[..len]).is_err());
}
