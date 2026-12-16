#![cfg(target_os = "linux")]

use std::fs;
use std::process::Command;

#[test]
fn unavailable_webview_preserves_previous_installation_and_history() {
    // Exercise the real dynamic loader before any code in the new shell can run.
    let home = std::env::temp_dir().join(format!("timetrace-probe-{}", std::process::id()));
    fs::create_dir(&home).unwrap();
    let data = home.join("timetrace");
    fs::create_dir(&data).unwrap();
    let db = data.join("data.db");
    let previous = home.join("TimeTrace");
    fs::write(&db, "history").unwrap();
    fs::write(&previous, "previous").unwrap();
    let lib = "libwebkit2gtk-4.1.so.0";
    fs::write(home.join(lib), "").unwrap();

    let result = Command::new(env!("CARGO_BIN_EXE_timetrace"))
        .current_dir(&home)
        .env_clear()
        .env("HOME", &home)
        .env("XDG_DATA_HOME", &home)
        .env("LD_LIBRARY_PATH", &home)
        .arg("--check-webview")
        .output()
        .unwrap();

    assert!(!result.status.success());
    assert!(String::from_utf8_lossy(&result.stderr).contains(lib));
    assert_eq!(fs::read_to_string(db).unwrap(), "history");
    assert_eq!(fs::read_to_string(previous).unwrap(), "previous");
    fs::remove_dir_all(home).unwrap();
}
