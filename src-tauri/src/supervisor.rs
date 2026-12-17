use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::{self, BufRead, BufReader, Read, Write};
use std::process::{Child, Command, Stdio};
use std::sync::{mpsc, Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

const LIMIT: usize = 1024 * 1024;
const OFFLINE: &str = "Нет связи со службой TimeTrace";
type Pending = HashMap<u64, mpsc::Sender<Value>>;

#[derive(Default)]
struct Channel {
    input: Option<mpsc::SyncSender<Vec<u8>>>,
    pending: Pending,
    sequence: u64,
    closed: bool,
}

pub struct Supervisor {
    channel: Arc<Mutex<Channel>>,
    monitor: Mutex<Option<thread::JoinHandle<()>>>,
}

fn spawn(cmd: &mut Command, channel: &Arc<Mutex<Channel>>) -> io::Result<Child> {
    let mut child = cmd.stdin(Stdio::piped()).stdout(Stdio::piped()).spawn()?;
    writer(child.stdin.take().unwrap(), channel);
    Ok(child)
}

fn writer(mut stdin: impl Write + Send + 'static, channel: &Arc<Mutex<Channel>>) {
    let (send, receive) = mpsc::sync_channel::<Vec<u8>>(64);
    let mut state = channel.lock().unwrap();
    if !state.closed {
        state.input = Some(send);
    }
    drop(state);
    thread::spawn(move || {
        for line in receive {
            if stdin.write_all(&line).is_err() {
                break;
            }
        }
    });
}

pub fn frames(input: impl Read) -> impl Iterator<Item = Value> {
    let mut input = BufReader::new(input);
    let mut buf = Vec::new();
    std::iter::from_fn(move || {
        buf.clear();
        input
            .by_ref()
            .take(LIMIT as u64 + 1)
            .read_until(b'\n', &mut buf)
            .ok()?;
        if buf.last() != Some(&b'\n') {
            return None;
        }
        serde_json::from_slice(&buf).ok()
    })
}

fn listen(input: impl Read, channel: &Arc<Mutex<Channel>>, emit: &impl Fn(Value)) {
    for value in frames(input) {
        if let Some(id) = value["id"].as_u64() {
            if let Some(tx) = channel.lock().unwrap().pending.remove(&id) {
                let _ = tx.send(value);
            }
        } else if matches!(
            value["event"].as_str(),
            Some("changed" | "progress" | "conflict" | "status" | "raise")
        ) && value["revision"].is_u64()
        {
            emit(value);
        }
    }
}

impl Supervisor {
    #[cfg(target_os = "linux")]
    pub fn attach(
        emit: impl Fn(Value) + Send + 'static,
        disconnect: impl FnOnce() + Send + 'static,
    ) -> Self {
        let channel = Arc::new(Mutex::new(Channel::default()));
        writer(io::stdout(), &channel);
        let shared = channel.clone();
        // This thread is blocked on the parent while the window exists.
        // Never join it on window close — the parent itself waits for EOF.
        thread::spawn(move || {
            listen(io::stdin(), &shared, &emit);
            shared.lock().unwrap().pending.clear();
            disconnect();
        });
        Self {
            channel,
            monitor: Mutex::new(None),
        }
    }

    pub fn start(mut cmd: Command, emit: impl Fn(Value) + Send + 'static) -> io::Result<Self> {
        let channel = Arc::new(Mutex::new(Channel::default()));
        let mut child = spawn(&mut cmd, &channel)?;
        let shared = channel.clone();
        let monitor = thread::spawn(move || {
            let mut failures = 0;
            loop {
                let started = Instant::now();
                listen(child.stdout.take().unwrap(), &shared, &emit);
                {
                    let mut state = shared.lock().unwrap();
                    state.input = None;
                    state.pending.clear();
                }
                // Never start a replacement until the old process has exited.
                if matches!(child.try_wait(), Ok(None)) && !shared.lock().unwrap().closed {
                    let _ = child.kill();
                }
                if child.wait().is_err() || shared.lock().unwrap().closed {
                    break;
                }
                if started.elapsed() > Duration::from_secs(60) {
                    failures = 0;
                }
                failures += 1;
                if failures > 3 {
                    emit(json!({"event":"changed","revision":failures}));
                    break;
                }
                thread::sleep(Duration::from_millis(250 * failures));
                if shared.lock().unwrap().closed {
                    break;
                }
                let replacement = spawn(&mut cmd, &shared);
                emit(json!({"event":"changed","revision":failures}));
                match replacement {
                    Ok(next) => child = next,
                    Err(_) => break,
                }
            }
        });
        Ok(Self {
            channel,
            monitor: Mutex::new(Some(monitor)),
        })
    }

    pub fn call(&self, mut frame: Value) -> Result<Value, &'static str> {
        let original = frame["id"]
            .as_u64()
            .filter(|n| *n < (1 << 53))
            .ok_or("Недопустимый номер запроса")?;
        let (tx, rx) = mpsc::channel();
        let id = {
            let mut state = self.channel.lock().unwrap();
            if state.closed {
                return Err(OFFLINE);
            }
            if state.pending.len() >= 64 {
                return Err("Очередь запросов заполнена");
            }
            // Each newly created WebView starts its own sequence at 1.
            state.sequence += 1;
            let id = state.sequence;
            frame["id"] = json!(id);
            let mut line = serde_json::to_vec(&frame).map_err(|_| "Ошибка кодирования")?;
            line.push(b'\n');
            if line.len() > LIMIT {
                return Err("Слишком большой запрос");
            }
            state
                .input
                .as_ref()
                .ok_or(OFFLINE)?
                .try_send(line)
                .map_err(|_| OFFLINE)?;
            state.pending.insert(id, tx);
            id
        };
        let mut reply = rx.recv_timeout(Duration::from_secs(60)).map_err(|_| {
            self.channel.lock().unwrap().pending.remove(&id);
            OFFLINE
        })?;
        reply["id"] = json!(original);
        Ok(reply)
    }

    pub fn stop(&self) {
        {
            let mut state = self.channel.lock().unwrap();
            state.closed = true;
            state.input = None;
        }
        if let Some(thread) = self.monitor.lock().unwrap().take() {
            let _ = thread.join();
        }
    }
}

impl Drop for Supervisor {
    fn drop(&mut self) {
        self.stop()
    }
}
#[cfg(all(test, target_os = "linux"))]
mod tests {
    use super::*;
    use serde_json::json;
    use std::{fs, path::PathBuf, process::Command, sync::mpsc, time::Duration};

    fn python() -> Command {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..");
        let mut cmd = Command::new(root.join(".venv/bin/python"));
        cmd.current_dir(&root).env("PYTHONPATH", root.join("src"));
        cmd
    }

    fn status() -> serde_json::Value {
        json!({"id":1,"v":1,"method":"status","params":{}})
    }

    #[test]
    fn exit_flushes_intervals() {
        let dir = std::env::temp_dir().join(format!("timetrace-bridge-{}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let db = dir.join("data.db");
        let mut cmd = python();
        cmd.args(["-c", "import sys; from timetrace.service import run_service; run_service(sys.stdin,sys.stdout,path=sys.argv[1],headless=True)"]).arg(&db);
        let core = Supervisor::start(cmd, |_| {}).unwrap();
        assert_eq!(core.call(status()).unwrap()["result"]["recording"], true);
        let mut unknown = status();
        unknown["method"] = json!("shell");
        assert_eq!(
            core.call(unknown).unwrap()["error"]["code"],
            "unknown_method"
        );
        core.stop();
        assert!(python().args(["-c","import sys,sqlite3; db=sqlite3.connect(sys.argv[1]); assert db.execute('SELECT count(*),count(end_ts) FROM presence_intervals').fetchone()==(1,1)"]).arg(&db).status().unwrap().success());
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn routes_out_of_order_replies_and_events_across_window_ids() {
        let mut cmd = python();
        cmd.args([
            "-uc",
            r#"import json,sys
requests = [json.loads(sys.stdin.readline()) for _ in range(2)]
print(json.dumps(dict(event="changed",revision=1)))
for r in reversed(requests):
    print(json.dumps(dict(id=r["id"],result=r["method"])))
sys.stdin.read()
"#,
        ]);
        let (send, receive) = mpsc::channel();
        let core = Supervisor::start(cmd, move |v| {
            let _ = send.send(v);
        })
        .unwrap();
        std::thread::scope(|s| {
            let first = s.spawn(|| core.call(status()).unwrap());
            let mut other = status();
            other["method"] = json!("catalog");
            assert_eq!(
                core.call(other).unwrap(),
                json!({"id":1,"result":"catalog"})
            );
            assert_eq!(first.join().unwrap(), json!({"id":1,"result":"status"}));
        });
        assert_eq!(
            receive.recv_timeout(Duration::from_secs(2)).unwrap()["event"],
            "changed"
        );
        core.stop();
    }

    #[test]
    fn worker_crash_does_not_replay_edits() {
        let mut cmd = python();
        cmd.args([
            "-uc",
            r#"import json,sys,os
for line in sys.stdin:
    r=json.loads(line)
    if r['method']=='edit': sys.exit(1)
    print(json.dumps(dict(id=r["id"],result=os.getpid())))
"#,
        ]);
        let (send, receive) = mpsc::channel();
        let core = Supervisor::start(cmd, move |v| {
            let _ = send.send(v);
        })
        .unwrap();
        let pid = core.call(status()).unwrap()["result"].clone();
        let mut edit = status();
        edit["method"] = json!("edit");
        assert!(core.call(edit).is_err());
        assert_eq!(
            receive.recv_timeout(Duration::from_secs(3)).unwrap()["event"],
            "changed"
        );
        assert_ne!(core.call(status()).unwrap()["result"], pid);
        core.stop();
    }
}
