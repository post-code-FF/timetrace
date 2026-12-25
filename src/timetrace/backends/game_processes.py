"""Read candidate processes locally. Only confirmed game identities leave this module."""
import ntpath
import os
import sqlite3
import threading
import time
from dataclasses import dataclass

import psutil

from timetrace.game_files import game_binary


@dataclass(frozen=True)
class ProcessObservation:
    pid: int
    started_ms: int
    source_id: str


def match_process(exe, args, steam_id, games):
    name = ntpath.basename(exe).casefold()
    if name in {"wine", "wine64", "wine-preloader", "wine64-preloader"}:
        name = next((ntpath.basename(s).casefold() for s in args
                     if s.casefold().endswith(".exe")), "")
    stem = name.removesuffix(".exe")
    if (not name or not game_binary(name) or stem.startswith(("python", "proton"))
            or stem in {"bash", "sh", "env", "gamescope", "lutris", "heroic", "wineboot",
                        "start", "cmd", "steam-runtime", "steamwebhelper", "rundll32",
                        "regsvr32", "msiexec", "winebus", "bwrap", "reaper", "gamemoderun",
                        "steam", "wineserver", "explorer", "services", "winedevice", "rpcss",
                        "conhost", "svchost", "plugplay", "pressure-vessel",
                        "steam-runtime-supervisor", "steamservice"}
            or any(part in stem for part in ("launcher", "helper", "updater", "crash",
                                             "overlay", "anti_cheat", "anticheat"))):
        return None
    direct = games.get(exe.casefold()) or games.get(name)
    if steam_id and steam_id.isdecimal():
        return games.get(f"steam_app_{steam_id}", direct)
    return direct


def _steam_id(process):
    env = process.environ()
    app = env.get("SteamAppId") or env.get("SteamGameId")
    if app and len(app) <= 20 and app.isdecimal() and int(app) > 0xFFFFFFFF:
        return str(int(app) >> 32)
    return app


def _process_game(exe, args, name, steam_id, games):
    result = match_process(exe, args, steam_id, games)
    # Wine may expose the Windows binary as comm and a Unix loader as exe.
    if not result and name.casefold().endswith(".exe") and ntpath.basename(exe).casefold().startswith("wine"):
        return match_process(name, [], steam_id, games)
    return result


def focused_game(resource, pid):
    """Use the window owner to distinguish games even when several run at once."""
    from timetrace.tracking.proton import is_wrapper
    if not is_wrapper(resource) or type(pid) is not int or pid <= 0:
        return resource
    from timetrace.app_names import installed_games
    try:
        process = psutil.Process(pid)
        if process.uids().real != os.getuid():
            return resource
        name = process.name()
        exe = process.exe() or name
        args = process.cmdline() if ntpath.basename(exe).casefold().startswith("wine") else []
        try:
            steam_id = _steam_id(process)
        except (psutil.AccessDenied, NotImplementedError):
            steam_id = None
        games = installed_games()
        # A portable Wine app may have no shortcut. Keep its executable identity
        # without classifying an unknown program as a game or exposing its path.
        if ntpath.basename(exe).casefold().startswith("wine") and name.casefold().endswith(".exe"):
            binary = ntpath.basename(name).casefold()
            games.setdefault(binary, binary)
        return _process_game(exe, args, name, steam_id, games) or resource
    except (OSError, psutil.Error, ValueError, OverflowError):
        return resource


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
            args = process.cmdline() if ntpath.basename(exe).lower().startswith("wine") else []
            steam_id = None
            if steam:
                try:
                    steam_id = _steam_id(process)
                except (psutil.AccessDenied, NotImplementedError):
                    complete = False
            source = _process_game(exe, args, name, steam_id, games)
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
