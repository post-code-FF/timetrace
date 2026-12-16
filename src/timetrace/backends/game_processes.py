"""Read candidate processes locally. Only confirmed game identities leave this module."""
import ntpath
import os
import sqlite3
import threading
import time
from dataclasses import dataclass

import psutil


@dataclass(frozen=True)
class ProcessObservation:
    pid: int
    started_ms: int
    source_id: str


def match_process(exe, args, steam_id, games):
    name = ntpath.basename(exe).casefold()
    if name in {"wine", "wine64", "wine-preloader", "wine64-preloader"}:
        name = next((ntpath.basename(s).casefold() for s in args[1:]
                     if s.casefold().endswith(".exe")), "")
    stem = name.removesuffix(".exe")
    if (not name or stem.startswith(("python", "proton"))
            or stem in {"bash", "sh", "env", "bwrap", "reaper", "gamemoderun", "steam", "proton", "wineserver", "explorer", "services",
                             "winedevice", "rpcss", "conhost", "svchost", "plugplay",
                             "pressure-vessel", "steam-runtime-supervisor", "steamservice"}
            or any(part in stem for part in ("launcher", "helper", "updater", "crash",
                                             "overlay", "anti_cheat", "anticheat"))):
        return None
    direct = games.get(exe.casefold()) or games.get(name)
    if steam_id and steam_id.isdecimal():
        return games.get(f"steam_app_{steam_id}", direct)
    return direct


def snapshot(games):
    if not games:
        return [], True
    result = []
    steam = any(name.startswith("steam_app_") for name in games)
    complete = True
    for process in psutil.process_iter():
        name = None
        try:
            # Ignore other users' and system processes before reading metadata.
            if hasattr(os, "getuid") and hasattr(process, "uids") and process.uids().real != os.getuid():
                continue
            name = process.name()
            if not name:
                continue
            try:
                exe = process.exe() or name
            except psutil.AccessDenied:
                exe = name
                if any(ntpath.basename(key) == name.casefold() for key in games):
                    complete = False
            args = process.cmdline() if name.lower().startswith("wine") else []
            steam_id = None
            if steam:
                try:
                    steam_id = process.environ().get("SteamAppId")
                except (psutil.AccessDenied, NotImplementedError):
                    if name.lower().endswith(".exe") or name.lower().startswith("wine"):
                        complete = False
            source = match_process(exe, args, steam_id, games)
            if source:
                result.append(ProcessObservation(process.pid, int(process.create_time()*1000), source))
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied:
            if not name or name.casefold() in games or name.lower().startswith("wine"):
                complete = False
    return result, complete


class GameMonitor:
    def __init__(self, candidates):
        self.candidates = candidates
        self.done = threading.Event()

    def start(self, callback):
        def watch():
            while not self.done.is_set():
                ts = time.time_ns() // 1_000_000
                try:
                    observed, complete = snapshot(self.candidates())
                except (OSError, sqlite3.Error, psutil.Error, RuntimeError):
                    observed, complete = [], False
                callback(ts, observed, complete)
                self.done.wait(5)
        self.thread = threading.Thread(target=watch, name="game-observer", daemon=True)
        self.thread.start()

    def stop(self):
        self.done.set()
        self.thread.join(timeout=2)
