"""Private JSON-lines adapter. The event loop owns the tracker and all edits."""
import base64
import json
import re
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from queue import Queue, Empty

from . import catalog, paths
from .backends.idle_base import NullIdleBackend
from .backends.window_base import NullActiveWindowBackend
from .backends.game_processes import GameMonitor
from .contract import Contract, ContractError
from .db import Store
from .icons import icon_png
from .statistics.intervals import intervals, sources
from .statistics.periods import Query
from .statistics.reports import app_report, sessions, summary
from .statistics.rollups import rebuild_chunk
from .sync import changes, extensions
from .sync.network import DesktopSync
from .sync.storage import SyncStore
from .tracking.coordinator import TrackingCoordinator
from .tracking.game_runs import GameTracker

LIMIT = 1024 * 1024
READS = {"app", "summary", "timeline", "sessions", "catalog", "conflicts"}
DEFAULTS = dict(theme="system", accent="#9979ff", gameMode="screen", gapMinutes=10, idleMinutes=5)


def now_ms():
    return time.time_ns() // 1_000_000


def validate(condition):
    if not condition:
        raise ContractError("invalid_params", "Проверьте параметры запроса")


def settings(conn):
    raw = dict(conn.execute("SELECT key,value FROM sync_settings WHERE key IN "
                            "('theme','accent','gameMode','gapMinutes','idleMinutes')"))
    return {k: type(v)(raw.get(k, v)) for k, v in DEFAULTS.items()}


def query(params, options):
    validate(params.keys() <= {"startMs", "endMs", "tz", "preset", "devices", "category",
                               "tags", "gameMode", "gapMinutes"})
    start, end = params["startMs"], params["endMs"]
    validate(type(start) is int and type(end) is int and 0 <= start < end < 32_503_680_000_000)
    for key in ("devices", "tags"):
        values = params.get(key, [])
        validate(isinstance(values, list) and len(values) <= 1024 and
                 all(isinstance(v, str) and len(v) <= 128 for v in values))
    validate(isinstance(params.get("tz"), str) and len(params["tz"]) <= 128)
    validate(params.get("category") is None or isinstance(params["category"], str))
    return Query(start, end, params["tz"], tuple(params.get("devices", [])), params.get("category"),
                 tuple(params.get("tags", [])), params.get("gameMode", options["gameMode"]),
                 params.get("gapMinutes", options["gapMinutes"]), params.get("preset", "custom"))


def timeline(conn, q, now):
    validate(q.end_ms - q.start_ms <= 26 * 3600000)
    meta = sources(conn)
    rows = []
    for device, kind, key, a, b in intervals(conn, meta, q.start_ms, min(now, q.end_ms)):
        if kind not in ("a", "p") or (q.devices and device not in q.devices):
            continue
        row = dict(device=device, startMs=a, endMs=b)
        if kind == "a":
            row["appId"] = meta[key]["id"]
        else:
            row["state"] = key
        rows.append(row)
    return dict(intervals=sorted(rows, key=lambda row: row["startMs"]))


def desktop_backends():
    from .backends.idle_factory import select_idle_backend
    from .backends.window_factory import select_window_backend
    from .env_detect import detect_desktop_environment, detect_session_type
    env = detect_desktop_environment(), detect_session_type()
    if sys.platform == "win32":
        from .backends.sleep_windows import WindowsSleepMonitor as Sleep
        from .backends.playback_windows import WindowsFullscreenPlayback
        playback = WindowsFullscreenPlayback()
    elif sys.platform == "darwin":
        from .backends.macos import MacOSSleepMonitor as Sleep, is_playing_fullscreen as playback
    else:
        from .backends.sleep_monitor import SleepMonitor as Sleep
        from .backends.playback_linux import is_playing_fullscreen as playback
    return dict(idle_backend=select_idle_backend(*env), window_backend=select_window_backend(*env),
                sleep_backend=Sleep(), fullscreen_playback=playback)


class Core:
    def __init__(self, path, *, headless=False):
        self.path = Path(path)
        self.headless = headless
        self.store = Store(path)
        self.store._conn.execute("PRAGMA journal_mode=WAL")
        self.replica = SyncStore(self.path)
        self.sync = None if headless else DesktopSync(self.replica)
        self.closed = threading.Event()
        self.owner = threading.get_ident()
        self.games = GameTracker(self.store, lambda: self.candidates().values())
        self.zone = None
        backends = (dict(idle_backend=NullIdleBackend(), window_backend=NullActiveWindowBackend())
                    if headless else desktop_backends())
        self.tracker = TrackingCoordinator(
            self.store, **backends, idle_threshold_ms=settings(self.store._conn)["idleMinutes"]*60000,
            game_tracker=self.games, game_monitor=None if headless else GameMonitor(self.candidates))
        self.tracker.start()
        self.tick()
        handlers = {method: self.handler(method) for method in READS | {"settings", "status", "edit",
                                                                       "resolve", "rebuild", "sync"}}
        self.dispatch = Contract(handlers).dispatch

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed.set()
        try:
            self.tracker.stop()
        finally:
            if self.sync:
                self.sync.close()
            self.store.close()

    def reader(self):
        conn = sqlite3.connect(self.path.resolve().as_uri()+"?mode=ro", uri=True)
        conn.set_progress_handler(self.closed.is_set, 10000)
        conn.execute("BEGIN")
        return closing(conn)

    def candidates(self):
        with self.reader() as conn:
            return catalog.game_candidates(conn)

    def tick(self):
        self.tracker.checkpoint()
        if self.zone:
            if not rebuild_chunk(self.store._conn, 7, self.zone):
                self.zone = None

    def handler(self, method):
        def call(params):
            try:
                if method in READS:
                    with self.reader() as conn:
                        return self.read(conn, method, dict(params))
                validate(threading.get_ident() == self.owner)
                return self.write(method, params)
            except (KeyError, ValueError, TypeError, StopIteration, OverflowError) as error:
                raise ContractError("invalid_params", "Недопустимые параметры запроса") from error
        return call

    def read(self, conn, method, params):
        if method == "conflicts":
            validate(not params)
            return changes.conflicts(conn)
        if method == "catalog":
            if not params:
                return catalog.catalog(conn)
            if set(params) == {"previewSplit"}:
                return catalog.preview_split(conn, params["previewSplit"])
            validate(set(params) == {"icon"} and isinstance(params["icon"], str))
            item = sources(conn).get(params["icon"])
            png = b""
            if item and item["device"] == self.store.device and item["resource"]:
                png = icon_png(item["resource"])
            return dict(dataUrl="data:image/png;base64,"+base64.b64encode(png).decode() if png else None)
        if method in ("app", "sessions"):
            app = params.pop("appId")
            validate(isinstance(app, str))
        if method == "sessions":
            cursor = params.pop("cursor", None)
        q = query(params, settings(conn))
        now = now_ms()
        if method == "timeline":
            return timeline(conn, q, now)
        if method == "app":
            return app_report(conn, q, app, now_ms=now)
        if method == "sessions":
            return sessions(conn, q, app, cursor, now_ms=now)
        return summary(conn, q, now)

    def hub(self):
        if self.sync and self.sync.hub:
            return self.sync.hub.digest
        link = self.replica.setting("link")
        return json.loads(link)["fingerprint"] if link else self.store.device

    def write(self, method, params):
        conn = self.store._conn
        if method == "status":
            validate(not params)
            backend = self.tracker._window_backend
            return dict(recording=not self.closed.is_set(), mobile=False, localDevice=self.store.device,
                        unavailable=isinstance(backend, NullActiveWindowBackend),
                        notice=getattr(backend, "extension_notice", None),
                        progress=0 if self.zone else None)
        if method == "settings":
            validate(params.keys() <= DEFAULTS.keys())
            options = settings(conn) | params
            validate(options["theme"] in ("system", "dark", "light") and
                     options["gameMode"] in ("runtime", "screen") and
                     re.fullmatch("#[0-9a-fA-F]{6}", options["accent"]) and
                     type(options["idleMinutes"]) is int and 1 <= options["idleMinutes"] <= 1440)
            with self.store.transaction():
                conn.execute("BEGIN IMMEDIATE")
                for key, value in params.items():
                    if key == "gapMinutes":
                        changes.local_edit(conn, self.hub(), dict(entity="settings", field=key, value=value))
                    else:
                        conn.execute("INSERT OR REPLACE INTO sync_settings VALUES(?,?)", (key, str(value)))
            if "idleMinutes" in params:
                self.tracker.update_idle_threshold(options["idleMinutes"])
            return settings(conn)
        if method == "edit":
            validate(set(params) == {"entity","field","value"} and params["field"] != "gapMinutes")
            return changes.local_edit(conn, self.hub(), params)
        if method == "resolve":
            validate(set(params) == {"id","value"})
            return changes.resolve(conn, params["id"], params["value"])
        if method == "rebuild":
            from zoneinfo import ZoneInfo
            validate(set(params) == {"tz"})
            self.zone = ZoneInfo(params["tz"]).key
            return {"started":True}
        return self.sync_action(conn, params)

    def sync_action(self, conn, params):
        action = params.get("action", "status")
        if action == "previewTransfer" and set(params) == {"action","from"}:
            validate(self.hub() != self.store.device)
            with conn:
                return extensions.preview_transfer(conn, params["from"], self.hub())
        if action == "transfer" and set(params) == {"action","id"}:
            with conn:
                validate(conn.execute("SELECT 1 FROM transfer_previews WHERE id=? AND new_hub=?",
                                      (params["id"], self.hub())).fetchone())
                return extensions.transfer(conn, params["id"])
        if not self.sync:
            raise ContractError("unavailable", "Синхронизация недоступна")
        if action == "pair" and params.keys() <= {"action","code","address"}:
            self.sync.pair(params["code"], params.get("address", ""))
        elif action == "host" and len(params) == 1:
            self.sync.host()
        elif action == "invite" and len(params) == 1 and self.sync.hub:
            return {"code":self.sync.hub.invite()}
        elif action == "disconnect" and len(params) == 1:
            self.sync.disconnect()
        else:
            validate(action == "status" and params.keys() <= {"action"})
        hub = self.hub()
        return dict(host=bool(self.sync.hub), linked=bool(self.replica.setting("link")),
                    message=self.sync.status, archives=[key for key, in conn.execute(
                        "SELECT DISTINCT hub FROM sync_devices WHERE hub<>? AND hub<>''", (hub,))])


def run_service(reader, writer, *, path=None, headless=False):
    incoming = Queue(maxsize=64)
    def receive():
        try:
            while line := reader.readline(LIMIT+1):
                oversized = len(line.encode("utf-8")) > LIMIT
                while line and not line.endswith("\n") and len(line) > LIMIT:
                    line = reader.readline(LIMIT+1)
                try:
                    incoming.put(None if oversized else json.loads(line))
                except (ValueError, RecursionError):
                    incoming.put(None)
        finally:
            incoming.put(eof)

    lock = threading.Lock()
    eof = object()
    def send(result):
        data = json.dumps(result, ensure_ascii=False, allow_nan=False)
        if len(data.encode()) > LIMIT:
            data = json.dumps(dict(id=result.get("id"), error=dict(code="too_large", message="Слишком много данных")))
        with lock:
            writer.write(data+"\n")
            writer.flush()

    with Core(path or paths.db_file_path(), headless=headless) as core, ThreadPoolExecutor(2) as pool:
        threading.Thread(target=receive, daemon=True).start()
        last = time.monotonic()
        revision = 0
        while True:
            if time.monotonic()-last >= 1:
                core.tick()
                last = time.monotonic()
                revision += 1
                if not headless and revision % 5 == 0:
                    send(dict(event="changed", revision=revision))
            try:
                request = incoming.get(timeout=.1)
            except Empty:
                core.tracker.process_pending_events()
                continue
            if request is eof:
                break
            if isinstance(request, dict) and request.get("method") in tuple(READS):
                pool.submit(lambda r: send(core.dispatch(r)), request)
            else:
                send(core.dispatch(request))
    return 0


if __name__ == "__main__":
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(run_service(sys.stdin, sys.stdout))
