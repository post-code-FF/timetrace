"""Private JSON-lines adapter. The event loop owns the tracker and all edits."""
import base64
import hashlib
import json
import os
import logging
import re
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from queue import Queue, Empty

from . import autostart, catalog, paths
from .config import load_config
from .backends.idle_base import NullIdleBackend
from .backends.window_base import NullActiveWindowBackend
from .backends.game_processes import GameMonitor
from .contract import Contract, ContractError
from .db import Store
from .icons import icon_png
from .statistics.intervals import intervals, sources
from .statistics.periods import Query
from .statistics.library import library
from .statistics.reports import app_report, sessions, summary
from .statistics.rollups import rebuild_chunk
from .sync import changes, extensions, service_icons
from .sync.network import DesktopSync
from .sync.storage import SyncStore
from .tracking.coordinator import TrackingCoordinator
from .tracking.game_runs import GameTracker
from .updates import Updater

LIMIT = 1024 * 1024
READS = {"app", "summary", "timeline", "sessions", "catalog", "conflicts"}
DEFAULTS = dict(theme="system", accent="#9979ff", gameMode="screen", gapMinutes=10, idleMinutes=5,
                updateHours=24, autoInstall=False)


def now_ms():
    return time.time_ns() // 1_000_000


def validate(condition):
    if not condition:
        raise ContractError("invalid_params", "Проверьте параметры запроса")


def settings(conn):
    raw = dict(conn.execute("SELECT key,value FROM sync_settings WHERE key IN "
                            "('theme','accent','gameMode','gapMinutes','idleMinutes','updateHours','autoInstall')"))
    raw["autoInstall"] = raw.get("autoInstall") == "1"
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
    validate(len(params.get("category") or "") <= 128)
    validate(params.get("preset", "custom") in (
        "today", "yesterday", "last7", "last14", "last30", "last90", "last6Months",
        "lastYear", "week", "month", "quarter", "halfYear", "year", "all", "custom"))
    validate(type(params.get("gapMinutes", 0)) is int and 0 <= params.get("gapMinutes", 0) <= 525600)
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
    from .backends.gamepad import LinuxGamepads
    return dict(gamepad=LinuxGamepads() if sys.platform.startswith("linux") else None,
                idle_backend=select_idle_backend(*env), window_backend=select_window_backend(*env),
                sleep_backend=Sleep(), fullscreen_playback=playback)


class Core:
    def __init__(self, path, *, headless=False):
        self.path = Path(path)
        self.headless = headless
        self._seen_icons = set()
        self._icon_worker = ThreadPoolExecutor(1, thread_name_prefix="app-icons")
        self.store = Store(path, on_app=self.capture_icon)
        self.store._conn.execute("PRAGMA journal_mode=WAL")
        self.replica = SyncStore(self.path)
        with self.store.transaction():
            from .tracking.proton import repair_history
            catalog.remember_history(self.store._conn, self.store.device)
            repair_history(self.store._conn, self.store.device)
        if not headless:
            self.import_preferences()
        self.sync = None if headless else DesktopSync(self.replica)
        self.closed = threading.Event()
        self.updater = Updater(self.replica, self.closed)
        self.update_hours = settings(self.store._conn)["updateHours"]
        self.owner = threading.get_ident()
        self.games = GameTracker(self.store, confirm=self.confirm_games)
        self.zone = None
        self.icon_offset = 0
        backends = (dict(idle_backend=NullIdleBackend(), window_backend=NullActiveWindowBackend())
                    if headless else desktop_backends())
        self.tracker = TrackingCoordinator(
            self.store, **backends, idle_threshold_ms=settings(self.store._conn)["idleMinutes"]*60000,
            game_tracker=self.games, game_monitor=None if headless else GameMonitor(self.candidates))
        self.tracker.start()
        self.tick()
        handlers = {method: self.handler(method) for method in READS | {"settings", "status", "edit",
                                                                       "resolve", "rebuild", "sync", "updates"}}
        self.dispatch = Contract(handlers).dispatch

    def import_preferences(self):
        try:
            previous = load_config(paths.config_file_path())
        except (OSError, ValueError, TypeError):
            return
        with self.store.transaction():
            conn = self.store._conn
            if previous.theme in ("light", "dark", "system"):
                conn.execute("INSERT OR IGNORE INTO sync_settings VALUES('theme',?)", (previous.theme,))
            if 1 <= previous.idle_threshold_minutes <= 1440:
                conn.execute("INSERT OR IGNORE INTO sync_settings VALUES('idleMinutes',?)",
                             (str(previous.idle_threshold_minutes),))

    def preferences(self):
        options = settings(self.store._conn)
        if not self.headless:
            options["autostart"] = autostart.is_autostart_enabled()
        return options

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed.set()
        try:
            self.tracker.stop()
        finally:
            if self.sync:
                self.sync.close()
            self._icon_worker.shutdown()
            self.store.close()

    def reader(self):
        conn = sqlite3.connect(self.path.resolve().as_uri()+"?mode=ro", uri=True)
        conn.set_progress_handler(self.closed.is_set, 10000)
        conn.execute("BEGIN")
        return closing(conn)

    def candidates(self):
        with self.reader() as conn:
            return catalog.game_candidates(conn)

    def confirm_games(self, observed):
        conn = self.store._conn
        known = set(catalog.game_candidates(conn, observed=observed).values())
        for sid in observed & known:
            row = conn.execute("SELECT resource FROM app_sources WHERE source_id=? AND device=?",
                               (sid, self.store.device)).fetchone()
            if row and row[0]:
                self.capture_icon(row[0])
        return known

    def capture_icon(self, resource):
        # A first launch can end before the periodic icon scan reaches it.
        if resource not in self._seen_icons:
            self._seen_icons.add(resource)
            self._icon_worker.submit(service_icons.capture, self.replica, resource)

    def collect_icons(self):
        self.icon_offset = service_icons.collect(self.replica, self.icon_offset)

    def tick(self):
        self.tracker.checkpoint()
        if not self.headless and getattr(sys, "frozen", False) and self.updater.due(self.update_hours):
            self.updater.start(automatic=True)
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
                result = catalog.catalog(conn)
                # Let visible rows refresh when an icon arrives after the history.
                revision = conn.execute("SELECT coalesce(max(revision),0) FROM icons128").fetchone()[0]
                catalogs = conn.execute("SELECT device,revision FROM sync_icons ORDER BY device").fetchall()
                result["iconRevision"] = hashlib.sha256(json.dumps([revision, catalogs]).encode()).hexdigest()
                return result
            if set(params) == {"previewMerge"}:
                return catalog.preview_merge(conn, params["previewMerge"], settings(conn)["gameMode"], now_ms())
            if set(params) == {"previewSplit"}:
                return catalog.preview_split(conn, params["previewSplit"])
            validate(set(params) == {"icon"} and isinstance(params["icon"], str))
            sid = params["icon"]
            validate(len(sid) <= 128)
            from .statistics.intervals import raw_sources
            item = raw_sources(conn).get(sid)
            png = b""
            if item and item["device"] == self.store.device and item["resource"]:
                png = icon_png(item["resource"])
            if item and not png:
                png = service_icons.remote_png(conn, item["device"], sid, item["label"])
            return dict(dataUrl="data:image/png;base64,"+base64.b64encode(png).decode() if png else None)
        if method in ("app", "sessions"):
            app = params.pop("appId")
            validate(isinstance(app, str))
        if method == "sessions":
            cursor = params.pop("cursor", None)
        if method == "summary" and params.get("view") == "list":
            params.pop("view")
            q = query(params, settings(conn))
            validate(not q.tags and ((q.game_mode == "screen" and not q.category) or
                (q.game_mode == "runtime" and q.category == "games" and q.preset == "all" and not q.start_ms)))
            return library(conn, q, now_ms())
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
        if method == "updates":
            validate(set(params) == {"action"} and params["action"] in ("check", "install"))
            return self.updater.start(installing=params["action"] == "install")
        if method == "status":
            validate(not params)
            backend = self.tracker._window_backend
            return dict(updates=self.updater.status(), recording=not self.closed.is_set(), mobile=False, localDevice=self.store.device,
                        unavailable=isinstance(backend, NullActiveWindowBackend),
                        notice=getattr(backend, "extension_notice", None),
                        progress=0 if self.zone else None)
        if method == "settings":
            validate(params.keys() <= DEFAULTS.keys() | {"autostart"})
            if "autostart" in params:
                validate(not self.headless and type(params["autostart"]) is bool and len(params) == 1)
                try:
                    autostart.set_autostart_enabled(params["autostart"], exec_path=os.getenv("TIMETRACE_SHELL"))
                except OSError as exc:
                    raise ContractError("unavailable", "Не удалось изменить автозапуск") from exc
                return self.preferences()
            if not params:
                return self.preferences()
            options = settings(conn) | params
            validate(options["theme"] in ("system", "dark", "light") and
                     options["gameMode"] in ("runtime", "screen") and
                     re.fullmatch("#[0-9a-fA-F]{6}", options["accent"]) and
                     type(options["updateHours"]) is int and options["updateHours"] in (0, 1, 6, 24, 168) and
                     type(options["autoInstall"]) is bool and
                     type(options["idleMinutes"]) is int and 1 <= options["idleMinutes"] <= 1440)
            with self.store.transaction():
                conn.execute("BEGIN IMMEDIATE")
                for key, value in params.items():
                    if key == "gapMinutes":
                        changes.local_edit(conn, self.hub(), dict(entity="settings", field=key, value=value))
                    else:
                        conn.execute("INSERT OR REPLACE INTO sync_settings VALUES(?,?)", (key, str(int(value) if type(value) is bool else value)))
            self.update_hours = options["updateHours"]
            if "idleMinutes" in params:
                self.tracker.update_idle_threshold(options["idleMinutes"])
            return self.preferences()
        if method == "edit":
            if set(params) == {"apps", "category"}:
                ids = params["apps"]
                validate(isinstance(ids, list) and 1 <= len(ids) <= 4096 and
                         all(isinstance(s, str) for s in ids) and len(ids) == len(set(ids)))
                with self.store.transaction():
                    conn.execute("BEGIN IMMEDIATE")
                    apps = {a["id"]: a for a in catalog.catalog(conn)["apps"]}
                    validate(set(ids) <= apps.keys())
                    hub = self.hub()
                    for key in ids:
                        for entity in dict.fromkeys([key, *apps[key]["sources"]]):
                            changes.local_edit(conn, hub, dict(entity=entity, field="category",
                                                              value=params["category"]))
                return dict(updated=len(ids))
            batch = set(params) == {"changes"}
            edits = params["changes"] if batch else [params]
            validate(isinstance(edits, list) and 1 <= len(edits) <= 16)
            validate(all(isinstance(e, dict) and set(e) == {"entity", "field", "value"}
                         and e["field"] != "gapMinutes" for e in edits))
            with self.store.transaction():
                conn.execute("BEGIN IMMEDIATE")
                hub = self.hub()
                result = [changes.local_edit(conn, hub, e) for e in edits]
            return result if batch else result[0]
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
        pairing = self.sync.status == "Подключение…"
        if pairing and action in ("pair", "host", "disconnect"):
            raise ContractError("busy", "Дождитесь завершения подключения")
        if action == "pair" and params.keys() <= {"action","code","address"}:
            validate(isinstance(params["code"], str) and len(params["code"]) <= 64
                     and isinstance(params.get("address", ""), str) and len(params.get("address", "")) <= 15)
            self.sync.pair(params["code"], params.get("address", ""))
        elif action == "host" and len(params) == 1:
            self.sync.host()
        elif action == "invite" and len(params) == 1 and self.sync.hub:
            from .sync.network import local_ipv4_addresses
            return {"code": self.sync.hub.invite(), "addresses": local_ipv4_addresses()}
        elif action == "disconnect" and len(params) == 1:
            self.sync.disconnect()
        else:
            validate(action == "status" and params.keys() <= {"action"})
        hub = self.hub()
        return dict(host=bool(self.sync.hub), linked=bool(self.replica.setting("link")),
                    pairing=pairing, message=self.sync.status, archives=[key for key, in conn.execute(
                        "SELECT DISTINCT hub FROM sync_devices WHERE hub<>? AND hub<>''", (hub,))])


def run_service(reader, writer, *, path=None, headless=False):
    incoming = Queue(maxsize=64)
    slots = threading.BoundedSemaphore(32)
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

    qt = cocoa_loop = None
    if not headless and sys.platform in ("darwin", "win32"):
        from PySide6.QtCore import QCoreApplication
        qt = QCoreApplication.instance() or QCoreApplication(["timetrace-core"])
        if sys.platform == "darwin":
            import objc
            from Foundation import NSDate, NSDefaultRunLoopMode, NSRunLoop
            cocoa_loop = NSRunLoop.currentRunLoop()

    with Core(path or paths.db_file_path(), headless=headless) as core, ThreadPoolExecutor(2) as pool:
        threading.Thread(target=receive, daemon=True).start()
        icons = None
        last = time.monotonic()
        revision = 0
        while True:
            if cocoa_loop is not None:
                # Qt timers alone do not service NSWorkspace and NSOperationQueue.
                with objc.autorelease_pool():
                    cocoa_loop.runMode_beforeDate_(NSDefaultRunLoopMode, NSDate.dateWithTimeIntervalSinceNow_(0.001))
                    qt.processEvents()
            elif qt is not None:
                qt.processEvents()
            if time.monotonic()-last >= 1:
                rebuilding = core.zone
                core.tick()
                last = time.monotonic()
                revision += 1
                if not headless and rebuilding:
                    send(dict(event="progress", revision=revision))
                if not headless and revision % 5 == 0:
                    if icons is None or icons.done():
                        if icons and icons.exception():
                            logging.warning("Не удалось обновить значки")
                        icons = pool.submit(core.collect_icons)
                    send(dict(event="changed", revision=revision))
            try:
                request = incoming.get(timeout=.1)
            except Empty:
                core.tracker.process_pending_events()
                continue
            if request is eof:
                break
            if isinstance(request, dict) and request.get("method") in tuple(READS):
                if slots.acquire(blocking=False):
                    future = pool.submit(lambda r: send(core.dispatch(r)), request)
                    future.add_done_callback(lambda _: slots.release())
                else:
                    send(dict(id=request.get("id"), error=dict(
                        code="busy", message="Очередь запросов заполнена. Повторите попытку.")))
            else:
                send(core.dispatch(request))
    return 0


if __name__ == "__main__":
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(run_service(sys.stdin, sys.stdout))
