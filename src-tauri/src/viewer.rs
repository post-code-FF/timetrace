//! On Linux the WebKit network process and graphics allocations survive the
//! last window. Keep the tracker and tray here, and give each window a fresh
//! process and private pipes. Only the tracker owns the database.
use crate::supervisor::{frames, Supervisor};
use serde_json::{json, Value};
use std::io::{self, Write};
use std::process::{Child, Command, Stdio};
use std::sync::{mpsc, Arc, Mutex};
use std::thread;
use tauri::{AppHandle, Manager};

struct Window {
    process: Child,
    messages: mpsc::SyncSender<Value>,
}

#[derive(Default)]
pub struct Viewer(Mutex<Option<Window>>);

impl Viewer {
    pub fn emit(&self, event: Value) {
        if let Some(window) = self.0.lock().unwrap().as_ref() {
            let _ = window.messages.try_send(event);
        }
    }

    pub fn open(&self, app: &AppHandle) -> io::Result<()> {
        let mut current = self.0.lock().unwrap();
        if let Some(window) = current.as_mut() {
            if window.process.try_wait()?.is_none() {
                let _ = window
                    .messages
                    .try_send(json!({"event":"raise","revision":0}));
                return Ok(());
            }
        }
        let core = app.state::<Arc<Supervisor>>().inner().clone();
        let mut process = Command::new(std::env::current_exe()?)
            .arg("--viewer")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()?;
        let mut input = process.stdin.take().unwrap();
        let output = process.stdout.take().unwrap();
        let (messages, queue) = mpsc::sync_channel::<Value>(64);
        thread::spawn(move || {
            for event in queue {
                if writeln!(input, "{event}").is_err() {
                    break;
                }
            }
        });
        *current = Some(Window {
            process,
            messages: messages.clone(),
        });
        let handle = app.clone();
        thread::spawn(move || {
            for frame in frames(output) {
                if frame["event"] == "quit" {
                    handle.exit(0);
                    break;
                }
                let id = frame["id"].clone();
                let reply = core.call(frame).unwrap_or_else(
                    |message| json!({"id":id,"error":{"code":"offline","message":message}}),
                );
                if messages.send(reply).is_err() {
                    break;
                }
            }
        });
        Ok(())
    }

    pub fn reap(&self) {
        let mut current = self.0.lock().unwrap();
        if let Some(window) = current.as_mut() {
            if matches!(window.process.try_wait(), Ok(Some(_))) {
                *current = None;
            }
        }
    }

    pub fn stop(&self) {
        if let Some(mut window) = self.0.lock().unwrap().take() {
            let _ = window.process.kill();
            let _ = window.process.wait();
        }
    }
}
