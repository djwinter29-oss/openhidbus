// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

use openhidbus_host::usb::{UsbSpeed, validate_interface};
use std::time::Duration;

fn configuration() -> [u8; 32] {
    [
        9, 2, 32, 0, 1, 1, 0, 0x80, 50, 9, 4, 0, 0, 2, 3, 0, 0, 0, 7, 5, 0x81, 3, 64, 0, 1, 7, 5,
        0x01, 3, 64, 0, 1,
    ]
}

#[test]
fn selected_interface_and_high_speed_polling_are_checked() {
    let mut descriptor = configuration();
    let result = validate_interface(&descriptor, 0, 0, UsbSpeed::Full).unwrap();
    assert_eq!((result.input, result.output), (0x81, 1));
    assert_eq!(result.maximum_poll_interval, Duration::from_millis(1));
    for (interval, micros) in [(1, 125), (2, 250), (3, 500), (4, 1000)] {
        descriptor[24] = interval;
        descriptor[31] = interval;
        let result = validate_interface(&descriptor, 0, 0, UsbSpeed::High).unwrap();
        assert_eq!(result.maximum_poll_interval, Duration::from_micros(micros));
    }
    assert!(validate_interface(&descriptor, 0, 1, UsbSpeed::High).is_err());
}

#[test]
fn rejects_malformed_or_incompatible_endpoints() {
    for (index, value) in [
        (2, 31),
        (13, 1),
        (14, 2),
        (15, 1),
        (16, 1),
        (18, 0),
        (20, 0x80),
        (21, 2),
        (22, 63),
        (24, 2),
        (27, 0x81),
        (29, 65),
    ] {
        let mut descriptor = configuration();
        descriptor[index] = value;
        assert!(
            validate_interface(&descriptor, 0, 0, UsbSpeed::Full).is_err(),
            "accepted mutation at {index}"
        );
    }
}

#[test]
fn finds_the_interface_in_a_composite_configuration() {
    let base = configuration();
    let mut composite = base[..9].to_vec();
    composite.extend_from_slice(&[9, 4, 1, 0, 1, 0xff, 0, 0, 0, 7, 5, 0x82, 2, 64, 0, 1]);
    composite.extend_from_slice(&base[9..]);
    let length = u16::try_from(composite.len()).unwrap().to_le_bytes();
    composite[2..4].copy_from_slice(&length);
    composite[4] = 2;
    assert!(validate_interface(&composite, 0, 0, UsbSpeed::Full).is_ok());
}
