use crate::supervisor::Supervisor;
use serde_json::Value;
use std::sync::Arc;
use tauri::Manager;

#[tauri::command]
pub async fn request(window: tauri::WebviewWindow, request: Value) -> Result<Value, String> {
    if window.label() != "main" {
        return Err("Неизвестное окно".into());
    }
    let core = window
        .try_state::<Arc<Supervisor>>()
        .ok_or("Служба не запущена")?
        .inner()
        .clone();
    tauri::async_runtime::spawn_blocking(move || core.call(request))
        .await
        .map_err(|_| "Не удалось выполнить запрос")?
        .map_err(String::from)
}

#[tauri::command]
pub fn quit(app: tauri::AppHandle) {
    #[cfg(target_os = "linux")]
    if app.try_state::<Arc<crate::viewer::Viewer>>().is_none() {
        println!("{}", serde_json::json!({"event":"quit"}));
        return;
    }
    app.exit(0)
}
