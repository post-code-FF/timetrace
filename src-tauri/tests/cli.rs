use std::process::Command;

#[test]
fn version_without_display_or_tracker() {
    let output = Command::new(env!("CARGO_BIN_EXE_timetrace"))
        .env_clear()
        .arg("--version")
        .output()
        .unwrap();
    assert!(output.status.success());
    assert_eq!(
        String::from_utf8_lossy(&output.stdout).trim(),
        "TimeTrace 1.0.0"
    );
}
