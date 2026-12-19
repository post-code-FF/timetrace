#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

mod commands;
mod instance;
mod supervisor;
#[cfg(target_os = "linux")]
mod viewer;
mod window;

use instance::Instance;
use std::{process::Command, sync::Arc, thread, time::Duration};
use supervisor::Supervisor;
use tauri::{Emitter, Manager, RunEvent};

struct Probe(bool);

#[cfg(target_os = "linux")]
mod shutdown {
    use std::sync::atomic::{AtomicBool, Ordering};
    static STOP: AtomicBool = AtomicBool::new(false);

    extern "C" fn request(_: libc::c_int) {
        STOP.store(true, Ordering::Relaxed);
    }

    pub fn install() {
        // Only set a lock-free flag in the signal handler. Exit from the shell loop.
        for sig in [libc::SIGINT, libc::SIGTERM] {
            unsafe {
                libc::signal(sig, request as *const () as libc::sighandler_t);
            }
        }
    }

    pub fn requested() -> bool {
        STOP.load(Ordering::Relaxed)
    }
}

#[tauri::command]
fn ui_ready(app: tauri::AppHandle) {
    if app.state::<Probe>().0 {
        app.exit(0);
    }
}

fn worker() -> std::io::Result<Command> {
    let exe = std::env::current_exe()?;
    #[cfg(debug_assertions)]
    let mut cmd = {
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .unwrap();
        let python = if cfg!(windows) {
            ".venv/Scripts/python.exe"
        } else {
            ".venv/bin/python"
        };
        let mut dev = Command::new(root.join(python));
        dev.current_dir(root)
            .env("PYTHONPATH", root.join("src"))
            .args(["-m", "timetrace.service"]);
        dev
    };
    #[cfg(not(debug_assertions))]
    let mut cmd = Command::new(exe.with_file_name(if cfg!(windows) {
        "timetrace-core.exe"
    } else {
        "timetrace-core"
    }));
    cmd.env("TIMETRACE_SHELL", exe);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08000000);
    }
    Ok(cmd)
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let has = |flag: &str| std::env::args_os().any(|arg| arg == flag);
    if has("--version") {
        let version = option_env!("TIMETRACE_PREVIEW_VERSION").unwrap_or(env!("CARGO_PKG_VERSION"));
        println!("TimeTrace {version}");
        return Ok(());
    }
    let probe = has("--check-webview");
    let minimized = has("--minimized");
    // A development build must never open the installed copy's database.
    #[cfg(debug_assertions)]
    if !probe {
        let profile = std::env::var_os("TIMETRACE_DEV_PROFILE")
            .map(std::path::PathBuf::from)
            .unwrap_or_else(|| {
                std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("target/profile")
            });
        for key in [
            "XDG_DATA_HOME",
            "XDG_CONFIG_HOME",
            "XDG_CACHE_HOME",
            "APPDATA",
            "LOCALAPPDATA",
        ] {
            std::env::set_var(key, profile.join(key));
        }
    }
    let is_viewer = cfg!(target_os = "linux") && has("--viewer") && !probe;
    // GTK needs no GL context for the tray. The UI only draws HTML and SVG.
    // Avoid loading a GPU driver and JIT compiler for a local dashboard.
    #[cfg(target_os = "linux")]
    {
        if std::env::var_os("GDK_GL").is_none() {
            std::env::set_var("GDK_GL", "disable");
        }
        if is_viewer || probe {
            for (key, value) in [
                ("WEBKIT_DISABLE_COMPOSITING_MODE", "1"),
                ("WEBKIT_SKIA_ENABLE_CPU_RENDERING", "1"),
                ("JSC_useJIT", "false"),
                ("__EGL_VENDOR_LIBRARY_FILENAMES", ""),
            ] {
                if std::env::var_os(key).is_none() {
                    std::env::set_var(key, value);
                }
            }
        }
    }
    let app = tauri::Builder::default()
        .manage(Probe(probe))
        .invoke_handler(tauri::generate_handler![
            ui_ready,
            commands::request,
            commands::quit
        ])
        .setup(move |app| {
            let handle = app.handle().clone();
            if probe {
                window::open(&handle, true)?;
                thread::spawn(move || {
                    thread::sleep(Duration::from_secs(15));
                    eprintln!("Нет ответа от интерфейса TimeTrace. Проверьте системный WebView.");
                    handle.exit(1);
                });
                return Ok(());
            }
            #[cfg(target_os = "linux")]
            if is_viewer {
                let events = handle.clone();
                let exit = handle.clone();
                let core = Supervisor::attach(
                    move |event| {
                        if event["event"] == "raise" {
                            let app = events.clone();
                            let _ = events.run_on_main_thread(move || window::raise(&app));
                        } else {
                            let _ = events.emit_to("main", "core-event", event);
                        }
                    },
                    move || exit.exit(0),
                );
                app.manage(Arc::new(core));
                window::open(&handle, false)?;
                return Ok(());
            }
            let Some(instance) = Instance::acquire(&app.path().app_local_data_dir()?, minimized)?
            else {
                handle.exit(0);
                return Ok(());
            };
            #[cfg(target_os = "linux")]
            shutdown::install();
            #[cfg(target_os = "linux")]
            let events = {
                let viewer = Arc::new(viewer::Viewer::default());
                app.manage(viewer.clone());
                viewer
            };
            #[cfg(not(target_os = "linux"))]
            let events = handle.clone();
            let core = Supervisor::start(worker()?, move |event| {
                #[cfg(target_os = "linux")]
                events.emit(event);
                #[cfg(not(target_os = "linux"))]
                let _ = events.emit_to("main", "core-event", event);
            })?;
            app.manage(Arc::new(core));
            if let Err(err) = window::tray(&handle) {
                eprintln!("Значок в области уведомлений недоступен. {err}");
            }
            if !minimized {
                window::raise(&handle);
            }
            thread::spawn(move || loop {
                thread::sleep(Duration::from_millis(300));
                #[cfg(target_os = "linux")]
                if shutdown::requested() {
                    handle.exit(0);
                    break;
                }
                #[cfg(target_os = "linux")]
                handle.state::<Arc<viewer::Viewer>>().reap();
                if instance.take_raise() {
                    let app = handle.clone();
                    if handle
                        .run_on_main_thread(move || window::raise(&app))
                        .is_err()
                    {
                        break;
                    }
                }
            });
            Ok(())
        })
        .build(tauri::generate_context!())?;
    app.run(move |handle, event| match event {
        RunEvent::ExitRequested {
            code: None, api, ..
        } if !is_viewer => api.prevent_exit(),
        RunEvent::Exit => {
            #[cfg(target_os = "linux")]
            if let Some(viewer) = handle.try_state::<Arc<viewer::Viewer>>() {
                viewer.stop();
            }
            if let Some(core) = handle.try_state::<Arc<Supervisor>>() {
                core.stop();
            }
        }
        #[cfg(target_os = "macos")]
        RunEvent::Reopen { .. } => window::raise(handle),
        _ => {}
    });
    Ok(())
}
