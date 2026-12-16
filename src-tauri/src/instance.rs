use std::fs::{File, TryLockError};
use std::io;
use std::path::{Path, PathBuf};

pub struct Instance {
    _lock: File,
    signal: PathBuf,
}

impl Instance {
    pub fn acquire(dir: &Path, minimized: bool) -> io::Result<Option<Self>> {
        std::fs::create_dir_all(dir)?;
        let lock = File::options()
            .create(true)
            .truncate(false)
            .read(true)
            .write(true)
            .open(dir.join("shell.lock"))?;
        let signal = dir.join("raise-window");
        match lock.try_lock() {
            Ok(()) => Ok(Some(Self {
                _lock: lock,
                signal,
            })),
            Err(TryLockError::WouldBlock) => {
                if !minimized {
                    match File::create_new(signal) {
                        Err(e) if e.kind() != io::ErrorKind::AlreadyExists => return Err(e),
                        _ => {}
                    }
                }
                Ok(None)
            }
            Err(TryLockError::Error(e)) => Err(e),
        }
    }

    pub fn take_raise(&self) -> bool {
        std::fs::remove_file(&self.signal).is_ok()
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn second_launch_without_tray() {
        let dir = std::env::temp_dir().join(format!("timetrace-instance-{}", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        let instance = Instance::acquire(&dir, false).unwrap().unwrap();
        assert!(Instance::acquire(&dir, true).unwrap().is_none());
        assert!(!instance.take_raise());
        assert!(Instance::acquire(&dir, false).unwrap().is_none());
        assert!(instance.take_raise());
        assert!(!instance.take_raise());
        drop(instance);
        assert!(Instance::acquire(&dir, false).unwrap().is_some());
        std::fs::remove_dir_all(dir).unwrap();
    }
}
