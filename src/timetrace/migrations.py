"""Upgrade all owners of the shared SQLite file before either starts writing."""
import sqlite3
import tempfile
import uuid
from contextlib import closing
from pathlib import Path

VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS tracking_state (key TEXT PRIMARY KEY, value INTEGER NOT NULL);

CREATE TABLE IF NOT EXISTS presence_intervals (
    id INTEGER PRIMARY KEY,
    state TEXT NOT NULL CHECK(state IN ('active', 'idle', 'sleep')),
    start_ts INTEGER NOT NULL,
    end_ts INTEGER
);

CREATE TABLE IF NOT EXISTS app_intervals (
    id INTEGER PRIMARY KEY,
    resource_class TEXT NOT NULL,
    window_title TEXT,
    start_ts INTEGER NOT NULL,
    end_ts INTEGER
);

CREATE TABLE IF NOT EXISTS sync_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sync_devices (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, os TEXT NOT NULL,
    observed INTEGER NOT NULL, live TEXT NOT NULL, token_hash TEXT, hub TEXT
);
CREATE TABLE IF NOT EXISTS sync_icons (
    device TEXT PRIMARY KEY, catalog TEXT NOT NULL, revision TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sync_history (
    device TEXT NOT NULL, kind TEXT NOT NULL, id INTEGER NOT NULL,
    start_ts INTEGER NOT NULL, end_ts INTEGER NOT NULL, label TEXT NOT NULL,
    PRIMARY KEY (device, kind, id)
);
CREATE INDEX IF NOT EXISTS sync_history_by_end ON sync_history(device, kind, end_ts);
CREATE INDEX IF NOT EXISTS apps_time ON app_intervals(start_ts, end_ts);
CREATE INDEX IF NOT EXISTS presence_time ON presence_intervals(start_ts, end_ts);
CREATE INDEX IF NOT EXISTS received_time ON sync_history(kind, start_ts, end_ts);
CREATE INDEX IF NOT EXISTS apps_by_resource ON app_intervals(resource_class);
CREATE INDEX IF NOT EXISTS received_by_label ON sync_history(kind,device,label);
CREATE TABLE change_log (
    revision INTEGER PRIMARY KEY AUTOINCREMENT, hub TEXT NOT NULL, op_id TEXT NOT NULL,
    origin TEXT NOT NULL, entity TEXT NOT NULL, field TEXT NOT NULL, body TEXT NOT NULL,
    UNIQUE(hub,op_id)
);
CREATE INDEX change_fields ON change_log(hub,entity,field);
CREATE TABLE heads(hub TEXT,entity TEXT,field TEXT,op_id TEXT,PRIMARY KEY(hub,entity,field,op_id));
CREATE TABLE conflicts(id TEXT PRIMARY KEY, hub TEXT, entity TEXT, field TEXT, body TEXT);
CREATE TABLE extension_cursors(hub TEXT,owner TEXT,stream TEXT,cursor INTEGER,
                               PRIMARY KEY(hub,owner,stream));
CREATE TABLE transfer_previews(id TEXT PRIMARY KEY, old_hub TEXT,new_hub TEXT,snapshot TEXT);
CREATE TABLE transfers(revision INTEGER PRIMARY KEY AUTOINCREMENT,hub TEXT NOT NULL,owner TEXT NOT NULL,
    kind TEXT NOT NULL,id INTEGER NOT NULL,UNIQUE(hub,owner,kind,id));
CREATE TABLE icons128(revision INTEGER PRIMARY KEY AUTOINCREMENT, device TEXT NOT NULL,
                      source_id TEXT NOT NULL, hash TEXT NOT NULL, pixels BLOB NOT NULL,
                      UNIQUE(device,source_id));
CREATE TABLE assignments (
    entity TEXT NOT NULL, field TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY(entity,field)
);
CREATE TABLE group_members(source_id TEXT PRIMARY KEY, app_id TEXT NOT NULL);
CREATE TABLE split_sources(source_id TEXT PRIMARY KEY);
CREATE TABLE app_sources (
    source_id TEXT PRIMARY KEY, device TEXT NOT NULL, resource TEXT, label TEXT NOT NULL,
    auto_category TEXT NOT NULL DEFAULT 'uncategorized', version INTEGER NOT NULL DEFAULT 1,
    UNIQUE(device,resource)
);
CREATE TABLE interval_sources (
    device TEXT NOT NULL, kind TEXT NOT NULL, id INTEGER NOT NULL, source_id TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1, PRIMARY KEY(device,kind,id)
);
CREATE TABLE dirty_ranges (
    revision INTEGER PRIMARY KEY AUTOINCREMENT, device TEXT NOT NULL, source_id TEXT,
    start_ts INTEGER NOT NULL, end_ts INTEGER NOT NULL
);
CREATE TABLE daily_totals (
    device TEXT NOT NULL, source_id TEXT NOT NULL, kind TEXT NOT NULL,
    day TEXT NOT NULL, tz TEXT NOT NULL, duration_ms INTEGER NOT NULL,
    start_ts INTEGER NOT NULL, end_ts INTEGER NOT NULL, revision INTEGER NOT NULL, segments TEXT,
    PRIMARY KEY (tz,day,device,kind,source_id)
);
CREATE TABLE session_breaks(device TEXT NOT NULL, ts INTEGER NOT NULL, PRIMARY KEY(device,ts));
"""

GAME_SCHEMA = """
CREATE TABLE {table} (
    device TEXT NOT NULL, id INTEGER NOT NULL, source_id TEXT NOT NULL,
    start_ts INTEGER NOT NULL, end_ts INTEGER, checkpoint INTEGER NOT NULL,
    version INTEGER NOT NULL DEFAULT 1, PRIMARY KEY(device,id)
);
CREATE TABLE {table}_changes(revision INTEGER PRIMARY KEY AUTOINCREMENT,
    device TEXT NOT NULL, id INTEGER NOT NULL, UNIQUE(device,id));
CREATE INDEX {table}_time ON {table}(device,start_ts,end_ts);
CREATE UNIQUE INDEX {table}_open ON {table}(device,source_id) WHERE end_ts IS NULL;
"""


def mark_dirty(conn: sqlite3.Connection, device: str, start_ms: int, end_ms: int) -> None:
    if end_ms > start_ms:
        conn.execute("INSERT INTO dirty_ranges(device,start_ts,end_ts) VALUES(?,?,?)",
                     (device, start_ms, end_ms))


def _seed(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT OR IGNORE INTO sync_settings VALUES ('id', ?)", (uuid.uuid4().hex,))
    device = conn.execute("SELECT value FROM sync_settings WHERE key='id'").fetchone()[0]
    # One initial range per owner, independent of the number of records.
    for owner, start, end in conn.execute("""
        SELECT device, min(first), max(last) FROM (
            SELECT ? device,min(start_ts) first,max(end_ts) last FROM app_intervals
            UNION ALL SELECT ?,min(start_ts),max(end_ts) FROM presence_intervals
            UNION ALL SELECT device,min(start_ts),max(end_ts) FROM sync_history GROUP BY device
        ) GROUP BY device HAVING max(last)>min(first)
    """, (device, device)):
        mark_dirty(conn, owner, start, end)


def _upgrade(conn: sqlite3.Connection) -> None:
    presence = conn.execute("SELECT sql FROM sqlite_master WHERE name='presence_intervals'").fetchone()
    widen = presence and "'sleep'" not in presence[0]
    if widen:
        conn.execute("ALTER TABLE presence_intervals RENAME TO presence_intervals_old")
    games = ("game_runs", "game_coverage")
    # executescript would implicitly commit the caller's transaction.
    for script in (SCHEMA, *(GAME_SCHEMA.format(table=t) for t in games)):
        for statement in script.split(";"):
            if statement.strip():
                conn.execute(statement)
    if widen:
        conn.execute("INSERT INTO presence_intervals SELECT id,state,start_ts,end_ts FROM presence_intervals_old")
        conn.execute("DROP TABLE presence_intervals_old")
    _seed(conn)
    for table in games:
        for action in ("INSERT", "UPDATE"):
            conn.execute(f"""
                CREATE TRIGGER stream_{table}_{action} AFTER {action} ON {table} BEGIN
                    DELETE FROM {table}_changes WHERE device=NEW.device AND id=NEW.id;
                    INSERT INTO {table}_changes(device,id) VALUES(NEW.device,NEW.id);
                END
            """)
    for table in ("app_intervals", "presence_intervals", "sync_history", *games):
        owner = ("(SELECT value FROM sync_settings WHERE key='id')"
                 if table in ("app_intervals", "presence_intervals") else "NEW.device")
        # No source limits a rebuild to the entire device, e.g. for legacy rows.
        source = "NEW.source_id" if table in games else "NULL"
        for action, row in (("INSERT", "NEW"), ("UPDATE", "NEW"),
                            ("UPDATE", "OLD"), ("DELETE", "OLD")):
            conn.execute(f"""
                CREATE TRIGGER dirty_{table}_{action}_{row} AFTER {action} ON {table}
                WHEN {row}.end_ts > {row}.start_ts BEGIN
                    INSERT INTO dirty_ranges(device,source_id,start_ts,end_ts)
                    VALUES({owner.replace("NEW.", row+".")},{source.replace("NEW.", row+".")},
                           {row}.start_ts,{row}.end_ts);
                END
            """)


def _backup(path: Path) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", suffix=".tmp",
                                     delete=False) as handle:
        temp = Path(handle.name)
    try:
        with closing(sqlite3.connect(path)) as reader, closing(sqlite3.connect(temp)) as dest:
            reader.backup(dest)
            if dest.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise sqlite3.DatabaseError("Повреждена резервная копия истории TimeTrace")
        temp.replace(temp.with_suffix(".bak"))
    finally:
        temp.unlink(missing_ok=True)


def migrate(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=30)) as conn:
        if conn.execute("PRAGMA user_version").fetchone()[0] == VERSION:
            return
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version == VERSION:
                return
            if version > VERSION:
                raise sqlite3.DatabaseError("База требует более новой версии TimeTrace")
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
                _backup(path)
            _upgrade(conn)
            conn.execute(f"PRAGMA user_version={VERSION}")
