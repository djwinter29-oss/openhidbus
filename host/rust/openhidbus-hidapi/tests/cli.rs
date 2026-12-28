use std::process::Command;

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
