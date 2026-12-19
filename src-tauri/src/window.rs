use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, WebviewUrl, WebviewWindowBuilder};

pub fn open(app: &AppHandle, probe: bool) -> tauri::Result<()> {
    if let Some(window) = app.get_webview_window("main") {
        window.unminimize()?;
        window.show()?;
        return window.set_focus();
    }
    WebviewWindowBuilder::new(app, "main", WebviewUrl::default())
        .title(app.config().product_name.as_deref().unwrap_or("TimeTrace"))
        .inner_size(1180.0, 780.0)
        .visible(!probe)
        .on_navigation(|url| {
            matches!(
                (url.scheme(), url.host_str()),
                ("tauri", Some("localhost")) | ("http", Some("tauri.localhost"))
            )
        })
        .build()?;
    Ok(())
}

pub fn raise(app: &AppHandle) {
    #[cfg(target_os = "linux")]
    if let Some(viewer) = app.try_state::<std::sync::Arc<crate::viewer::Viewer>>() {
        if let Err(e) = viewer.open(app) {
            eprintln!("Не удалось открыть окно TimeTrace. {e}");
        }
        return;
    }
    if let Err(e) = open(app, false) {
        eprintln!("Не удалось открыть окно TimeTrace. {e}");
    }
}

pub fn tray(app: &AppHandle) -> tauri::Result<()> {
    #[cfg(target_os = "linux")]
    {
        let available = std::process::Command::new("gdbus")
            .args([
                "call",
                "--session",
                "--dest",
                "org.freedesktop.DBus",
                "--object-path",
                "/org/freedesktop/DBus",
                "--method",
                "org.freedesktop.DBus.NameHasOwner",
                "org.kde.StatusNotifierWatcher",
                "--timeout",
                "2",
            ])
            .output()
            .is_ok_and(|r| {
                r.status.success() && String::from_utf8_lossy(&r.stdout).contains("true")
            });
        if !available {
            return Ok(());
        }
    }
    let open = MenuItem::with_id(app, "show", "Открыть", true, None::<&str>)?;
    let exit = MenuItem::with_id(app, "exit", "Выйти", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&open, &exit])?;
    let mut builder = TrayIconBuilder::new()
        .menu(&menu)
        .tooltip(app.config().product_name.as_deref().unwrap_or("TimeTrace"))
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id().as_ref() {
            "show" => raise(app),
            "exit" => app.exit(0),
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                let app = tray.app_handle();
                if let Some(window) = app.get_webview_window("main") {
                    let _ = window.close();
                } else {
                    raise(app);
                }
            }
        });
    #[cfg(target_os = "macos")]
    {
        builder = builder.icon_templated(tauri::include_image!("icons/macos-tray.png"));
    }
    #[cfg(not(target_os = "macos"))]
    if let Some(icon) = app.default_window_icon() {
        builder = builder.icon(icon.clone());
    }
    builder.build(app)?;
    Ok(())
}
