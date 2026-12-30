// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

use std::process::Command;

#[cfg(target_os = "linux")]
#[test]
fn help_and_unsupported_commands_do_not_require_hardware() {
    let binary = env!("CARGO_BIN_EXE_ohbp");
    let help = Command::new(binary).arg("--help").output().unwrap();
    assert!(help.status.success());
    assert!(
        String::from_utf8(help.stdout)
            .unwrap()
            .contains("device list")
    );
    let unsupported = Command::new(binary)
        .args(["i2cdetect", "-y", "0"])
        .output()
        .unwrap();
    assert_eq!(unsupported.status.code(), Some(2));
    assert!(unsupported.stdout.is_empty());
}

#[cfg(not(target_os = "linux"))]
#[test]
fn other_platforms_report_that_linux_is_required() {
    let output = Command::new(env!("CARGO_BIN_EXE_ohbp"))
        .arg("--help")
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(1));
    assert!(output.stdout.is_empty());
    assert!(
        String::from_utf8(output.stderr)
            .unwrap()
            .contains("requires Linux")
    );
}
