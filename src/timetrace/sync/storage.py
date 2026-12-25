"""Local identity, cursors and received history. The tracking tables stay local."""
import base64
import json
import re
import ntpath
import platform
import socket
import sqlite3
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from timetrace.migrations import migrate
from timetrace.app_names import display_name
from timetrace.db import AppInterval, PresenceInterval

BATCH_SIZE = 256
ICON_SIZE = 24
MAX_ICONS = 128
ICON_ENCODED_SIZE = ICON_SIZE * ICON_SIZE * 4 * 4 // 3
ICON_PATTERN = re.compile(r"[A-Za-z0-9+/]{" + str(ICON_ENCODED_SIZE) + r"}")
BATCHES_PER_STREAM = 16
TABLES = {"p": ("presence_intervals", "state"), "a": ("app_intervals", "resource_class")}


@dataclass(frozen=True)
class Device:
    id: str
    name: str
    os_name: str

    @property
    def label(self) -> str:
        return f"{self.name} · {self.os_name}"


def platform_name() -> str:
    if sys.platform == "win32":
        return "Windows 11" if sys.getwindowsversion().build >= 22000 else "Windows 10"
    if sys.platform.startswith("linux"):
        try:
            return platform.freedesktop_os_release().get("NAME", "Linux")
        except OSError:
            return "Linux"
    if sys.platform == "darwin":
        return "macOS"
    return platform.system()


def valid_id(value) -> bool:
    return (isinstance(value, str) and len(value) == 32
            and all(c in "0123456789abcdef" for c in value))


def valid_number(value) -> bool:
    return type(value) is int and 0 <= value < 2**63


def validate_rows(kind, rows) -> None:
    if kind not in TABLES or not isinstance(rows, list) or len(rows) > BATCH_SIZE:
        raise ValueError("Invalid history batch")
    previous = 0
    for row in rows:
        if not isinstance(row, list) or len(row) != 4:
            raise ValueError("Invalid interval")
        row_id, start, end, label = row
        if not (all(map(valid_number, (row_id, start, end))) and row_id > previous
                and start <= end and isinstance(label, str) and 0 < len(label) <= 512
                and (kind != "p" or label in ("active", "idle", "sleep"))):
            raise ValueError("Invalid interval fields")
        previous = row_id


def validate_device(status) -> None:
    if not (isinstance(status, dict) and valid_id(status.get("id"))
            and all(isinstance(status.get(key), str) and 0 < len(status[key]) <= 128
                    for key in ("name", "os"))
            and valid_number(status.get("observed")) and isinstance(status.get("live"), dict)):
        raise ValueError("Invalid device")
    for kind, interval in status["live"].items():
        validate_rows(kind, [interval])


def icon_catalog(value) -> dict[str, str]:
    if not isinstance(value, dict) or len(value) > MAX_ICONS:
        return {}
    return {
        label: pixels for label, pixels in value.items()
        if isinstance(label, str) and 0 < len(label) <= 512
        and isinstance(pixels, str) and len(pixels) == ICON_ENCODED_SIZE
        and ICON_PATTERN.fullmatch(pixels)
    }


class SyncStore:
    def __init__(self, path: Path, *, name: str | None = None, os_name: str | None = None):
        self.path = Path(path)
        migrate(self.path)
        with self._connect() as conn:
            device_id = conn.execute("SELECT value FROM sync_settings WHERE key='id'").fetchone()[0]
            self._repair_remote_labels(conn)
        self.local = Device(device_id, (name or socket.gethostname() or "TimeTrace")[:128],
                            (os_name or platform_name())[:128])

    @staticmethod
    def _repair_remote_labels(conn):
        # Older builds kept the first label forever. Only replace that stale
        # default, never a richer name received separately or a user assignment.
        if conn.execute("SELECT 1 FROM sync_settings WHERE key='repairedSourceLabels'").fetchone():
            return
        bounds = conn.execute("""SELECT device,source_id,min(id),max(id)
            FROM interval_sources WHERE kind='a' GROUP BY device,source_id
            HAVING min(id)<>max(id)""").fetchall()
        for device, sid, first, last in bounds:
            labels = dict(conn.execute("""SELECT id,label FROM sync_history
                WHERE device=? AND kind='a' AND id IN (?,?)""", (device, first, last)))
            if len(labels) == 2 and labels[first] != labels[last]:
                conn.execute("""UPDATE app_sources SET label=?,version=version+1
                    WHERE device=? AND source_id=? AND resource IS NULL AND label=?""",
                    (labels[last], device, sid, labels[first]))
        conn.execute("INSERT OR IGNORE INTO sync_settings VALUES('repairedSourceLabels', '1')")

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.path, timeout=3)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def setting(self, key: str) -> str | None:
        with self._connect() as conn:
            result = conn.execute("SELECT value FROM sync_settings WHERE key=?", (key,)).fetchone()
        return result[0] if result else None

    def set_setting(self, key: str, value: str | None) -> None:
        with self._connect() as conn:
            if value is None:
                conn.execute("DELETE FROM sync_settings WHERE key=?", (key,))
            else:
                conn.execute("INSERT OR REPLACE INTO sync_settings VALUES (?, ?)", (key, value))

    def replace_setting(self, key: str, previous: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE sync_settings SET value=? WHERE key=? AND value=?",
                         (value, key, previous))

    def devices(self) -> list[Device]:
        with self._connect() as conn:
            return [Device(*row) for row in conn.execute(
                "SELECT id, name, os FROM sync_devices ORDER BY name, os, id"
            )]

    def icons(self, device: str) -> dict[str, str]:
        with self._connect() as conn:
            row = conn.execute("SELECT catalog FROM sync_icons WHERE device=?", (device,)).fetchone()
        return json.loads(row[0]) if row else {}

    @staticmethod
    def _save_icons(conn, device: str, catalog: dict[str, str]) -> None:
        serialized = json.dumps(catalog, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        revision = sha256(serialized.encode()).hexdigest()
        conn.execute(
            "INSERT INTO sync_icons VALUES (?, ?, ?) ON CONFLICT(device) DO UPDATE SET "
            "catalog=excluded.catalog, revision=excluded.revision WHERE revision<>excluded.revision",
            (device, serialized, revision),
        )

    def icon_revisions(self, *, hub: str | None = None) -> dict[str, str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT device, revision FROM sync_icons" if hub is None else
                "SELECT device, revision FROM sync_icons JOIN sync_devices ON device=id WHERE hub=?",
                () if hub is None else (hub,),
            )
            return dict(rows)

    def icon_revision(self, device: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT revision FROM sync_icons WHERE device=?", (device,)).fetchone()
        return row[0] if row else None

    def save_local_icons(self, catalog: dict[str, str]) -> None:
        with self._connect() as conn:
            self._save_icons(conn, self.local.id, icon_catalog(catalog))

    @staticmethod
    def saved_labels(conn, device):
        return dict(conn.execute("SELECT resource,label FROM app_sources WHERE device=? "
                                 "AND resource IS NOT NULL", (device,)))

    def recent_apps(self) -> list[str]:
        with self._connect() as conn:
            return [row[0] for row in conn.execute(
                "SELECT resource_class FROM (SELECT resource_class,start_ts FROM app_intervals "
                "UNION ALL SELECT a.resource,g.start_ts FROM app_sources a JOIN game_runs g "
                "USING(device,source_id) WHERE a.device=? AND a.resource IS NOT NULL) "
                "GROUP BY resource_class ORDER BY MAX(start_ts) DESC LIMIT ?", (self.local.id, MAX_ICONS)
            )]

    def save_device(self, status: dict, token_hash: str | None = None, *, hub: str | None = None) -> None:
        validate_device(status)
        if status["id"] == self.local.id:
            return
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO sync_devices VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET name=excluded.name, os=excluded.os, "
                "observed=excluded.observed, live=excluded.live, "
                "token_hash=COALESCE(excluded.token_hash, sync_devices.token_hash), "
                "hub=COALESCE(excluded.hub, sync_devices.hub) "
                "WHERE excluded.observed >= sync_devices.observed OR excluded.token_hash IS NOT NULL "
                "OR (excluded.hub IS NOT NULL AND COALESCE(sync_devices.hub, '') <> excluded.hub)",
                (status["id"], status["name"], status["os"], status["observed"],
                 json.dumps(status["live"]), token_hash, hub),
            )
            if catalog := icon_catalog(status.get("icons")):
                self._save_icons(conn, status["id"], catalog)

    def device_token(self, device: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT token_hash FROM sync_devices WHERE id=?", (device,)).fetchone()
        return row[0] if row else None

    def paired_statuses(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, name, os, observed, live FROM sync_devices "
                "WHERE token_hash IS NOT NULL ORDER BY id"
            ).fetchall()
        return [
            {"id": device, "name": name, "os": os_name, "observed": ts, "live": json.loads(live)}
            for device, name, os_name, ts, live in rows
        ]

    def _local_intervals(self, kind: str, cursor: int, live_at: int | None = None) -> list:
        table, label_column = TABLES[kind]
        if live_at is None:
            selection = "id > ? AND end_ts IS NOT NULL"
            # Older versions could record a backwards interval after a clock change.
            end_column = "MAX(start_ts, end_ts)"
            args = (cursor, BATCH_SIZE)
        else:
            selection = "end_ts IS NULL AND start_ts <= ?"
            end_column = "?"
            args = (live_at, live_at, 1)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT id, start_ts, {end_column}, {label_column} FROM {table} "
                f"WHERE {selection} ORDER BY id LIMIT ?", args,
            ).fetchall()
            if kind == "a" and rows:
                saved = self.saved_labels(conn, self.local.id)
                return [[row_id, start, end, saved.get(label) or self.app_label(label)]
                        for row_id, start, end, label in rows]
        return [list(row) for row in rows]

    @staticmethod
    def app_label(resource: str) -> str:
        label = display_name(resource)
        if label == resource or label == resource.removesuffix(".exe"):
            label = ntpath.basename(label)
        return (label or "Приложение")[:512]

    def device_status(self) -> dict:
        with self._connect() as conn:
            heartbeat = conn.execute(
                "SELECT value FROM tracking_state WHERE key='heartbeat'"
            ).fetchone()
        observed = heartbeat[0] if heartbeat else 0
        live = {}
        for kind in TABLES:
            if rows := self._local_intervals(kind, 0, live_at=observed):
                live[kind] = rows[0]
        with self._connect() as conn:
            icon = conn.execute(
                "SELECT catalog, revision FROM sync_icons WHERE device=?", (self.local.id,)
            ).fetchone()
        return {"id": self.local.id, "name": self.local.name, "os": self.local.os_name,
                "observed": observed, "live": live,
                "icons": json.loads(icon[0]) if icon else {},
                "icon_revision": icon[1] if icon else None}

    def _batches(self, cursors: dict, read):
        for kind in TABLES:
            cursor = cursors.get(kind, 0)
            for _ in range(BATCHES_PER_STREAM):
                rows = read(kind, cursor)
                if not rows:
                    break
                yield {"kind": kind, "rows": rows}
                cursor = rows[-1][0]
                if len(rows) < BATCH_SIZE:
                    break

    def local_batches(self, cursors: dict):
        return self._batches(cursors, self._local_intervals)

    def remote_batches(self, device: str, cursors: dict):
        def read(kind, cursor):
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT id, start_ts, end_ts, label FROM sync_history "
                    "WHERE device=? AND kind=? AND id>? ORDER BY id LIMIT ?",
                    (device, kind, cursor, BATCH_SIZE),
                ).fetchall()
            return [list(row) for row in rows]
        return self._batches(cursors, read)

    def cursors(self, *, device: str | None = None, hub: str | None = None) -> dict[str, dict[str, int]]:
        query = "SELECT device, kind, MAX(id) FROM sync_history"
        args = ()
        if device is not None:
            query += " WHERE device=?"
            args = (device,)
        elif hub is not None:
            query += " WHERE device IN (SELECT id FROM sync_devices WHERE hub=?)"
            args = (hub,)
        with self._connect() as conn:
            rows = conn.execute(query + " GROUP BY device, kind", args)
            result = {}
            for device, kind, last in rows:
                result.setdefault(device, {})[kind] = last
        return result

    def apply_batch(self, device: str, kind: str, rows: list) -> None:
        if not valid_id(device) or device == self.local.id:
            raise ValueError("Invalid history owner")
        validate_rows(kind, rows)
        with self._connect() as conn:
            conn.executemany("INSERT OR IGNORE INTO sync_history VALUES (?, ?, ?, ?, ?, ?)",
                             [(device, kind, *row) for row in rows])

    def _intervals(self, device: str, kind: str, start: int, end: int) -> list:
        with self._connect() as conn:
            conn.execute("BEGIN")
            rows = conn.execute(
                "SELECT id, start_ts, end_ts, label FROM sync_history "
                "WHERE device=? AND kind=? AND start_ts < ? AND end_ts > ? ORDER BY id",
                (device, kind, end, start),
            ).fetchall()
            status = conn.execute("SELECT live FROM sync_devices WHERE id=?", (device,)).fetchone()
            live = json.loads(status[0]).get(kind) if status else None
            if live and live[1] < end and live[2] > start and not conn.execute(
                "SELECT 1 FROM sync_history WHERE device=? AND kind=? AND id=?",
                (device, kind, live[0]),
            ).fetchone():
                rows.append(live)
        return [(row_id, max(a, start), min(b, end), label) for row_id, a, b, label in rows if b > a]

    def presence(self, device: str, start: int, end: int) -> list[PresenceInterval]:
        return [PresenceInterval(row_id, label, a, b)
                for row_id, a, b, label in self._intervals(device, "p", start, end)]

    def apps(self, device: str, start: int, end: int) -> list[AppInterval]:
        rows = self._intervals(device, "a", start, end)
        icons = self.icons(device) if rows else {}
        pixels = {label: base64.b64decode(icons[label]) for label in {row[3] for row in rows}
                  if label in icons}
        return [AppInterval(row_id, label, None, a, b, label, pixels.get(label))
                for row_id, a, b, label in rows]
