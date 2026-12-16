#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

use std::time::Duration;
use tauri::{Manager, WebviewUrl, WebviewWindowBuilder};

struct Probe(bool);

#[tauri::command]
fn ui_ready(app: tauri::AppHandle) {
    if app.state::<Probe>().0 {
        app.exit(0);
    }
}

fn main() {
    let probe = std::env::args_os().any(|arg| arg == "--check-webview");
    let result = tauri::Builder::default()
        .manage(Probe(probe))
        .invoke_handler(tauri::generate_handler![ui_ready])
        .setup(move |app| {
            WebviewWindowBuilder::new(app, "main", WebviewUrl::default())
                .title("TimeTrace")
                .inner_size(1180.0, 780.0)
                .visible(!probe)
                .on_navigation(|url| {
                    matches!(
                        (url.scheme(), url.host_str()),
                        ("tauri", Some("localhost")) | ("http", Some("tauri.localhost"))
                    )
                })
                .build()?;
            if probe {
                let handle = app.handle().clone();
                std::thread::spawn(move || {
                    std::thread::sleep(Duration::from_secs(15));
                    eprintln!("Нет ответа от интерфейса TimeTrace. Проверьте системный WebView.");
                    handle.exit(1);
                });
            }
            Ok(())
        })
        .run(tauri::generate_context!());
    if let Err(error) = result {
        eprintln!("Не удалось открыть интерфейс TimeTrace. Проверьте системный WebView. {error}");
        std::process::exit(1);
    }
}
