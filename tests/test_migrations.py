import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from timetrace import migrations
from timetrace.db import Store
from timetrace.sync.storage import SyncStore


@pytest.fixture
def legacy(tmp_path):
    path = tmp_path / "old.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript(Path("contracts/fixtures/legacy.sql").read_text())
    return path


def snapshot_legacy(path):
    with closing(sqlite3.connect(path)) as conn:
        return {t: conn.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall()
                for t in ("app_intervals", "presence_intervals", "sync_history",
                          "sync_settings", "sync_devices", "tracking_state", "sync_icons")}


def count_rows(path, table):
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_upgrade_twice(legacy):
    before = snapshot_legacy(legacy)
    migrations.migrate(legacy)
    migrations.migrate(legacy)
    assert snapshot_legacy(legacy) == before
    backup, = legacy.parent.glob("*.bak")
    assert snapshot_legacy(backup) == before
    # Windows exposes the read-only attribute here, not the file ACL.
    if os.name == "posix":
        assert backup.stat().st_mode & 0o077 == 0
    assert SyncStore(legacy).cursors() == {"b" * 32: {"a": 8}}
    assert count_rows(legacy, "dirty_ranges") == 2


def test_interrupted_upgrade(legacy, monkeypatch):
    before = snapshot_legacy(legacy)
    with monkeypatch.context() as patch:
        def abort(conn):
            conn.execute("DELETE FROM sync_history")
            raise RuntimeError("interrupted")
        patch.setattr(migrations, "_seed", abort)
        with pytest.raises(RuntimeError, match="interrupted"):
            Store(legacy)
    assert snapshot_legacy(legacy) == before
    with closing(sqlite3.connect(legacy)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone() == (0,)
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='game_runs'").fetchall()
    migrations.migrate(legacy)
    assert snapshot_legacy(legacy) == before


def test_unknown_run_time(legacy):
    SyncStore(legacy)
    assert count_rows(legacy, "game_runs") == count_rows(legacy, "game_coverage") == 0


def test_late_close(tmp_path):
    path = tmp_path / "data.db"
    hub = SyncStore(path)
    remote = "b" * 32
    period = [1, 86_399_000, 172_801_000, "Editor"]
    hub.save_device(dict(id=remote, name="B", os="Linux", observed=86_400_000,
                         live={"a": [1, period[1], 86_400_000, "Editor"]}))
    for _ in range(2):
        hub.apply_batch(remote, "a", [period])
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT device,start_ts,end_ts FROM dirty_ranges").fetchall() == [
            (remote, *period[1:3])]
    assert len(hub._intervals(remote, "a", 0, 180_000_000)) == 1
    store = Store(path)
    store.open_app_interval("editor", None, 1000)
    with pytest.raises(RuntimeError), store.transaction():
        store.close_open_app_interval(2000)
        raise RuntimeError()
    assert count_rows(path, "dirty_ranges") == 1
    store.close_open_app_interval(3000)
    assert count_rows(path, "dirty_ranges") == 2
    store.close()


def test_replaced_boundaries(legacy):
    migrations.migrate(legacy)
    with closing(sqlite3.connect(legacy)) as conn:
        conn.execute("DELETE FROM dirty_ranges")
        conn.execute("UPDATE sync_history SET end_ts=330")
        conn.execute("DELETE FROM app_intervals")
        assert set(conn.execute("SELECT start_ts,end_ts FROM dirty_ranges")) == {
            (300, 410), (300, 330), (100, 200)}
