import json
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from timetrace.db import Store
from timetrace.sync.storage import SyncStore
from timetrace.statistics.periods import Query, bounds, compare_bounds
from timetrace.statistics.reports import summary, app_report, sessions
from timetrace.statistics.rollups import rebuild_chunk

DAY = 86400000
H = 3600000
Q = Query(0, DAY, "UTC")


def fixture(name):
    return json.loads(Path(f"contracts/fixtures/{name}.json").read_text())


@pytest.fixture
def db(tmp_path):
    store = Store(tmp_path / "test.db")
    yield store._conn
    store.close()


def add_app(db, name="game", category="games"):
    db.execute("INSERT INTO app_sources(source_id,device,resource,label,auto_category) "
               "SELECT ?,value,?,?,? FROM sync_settings WHERE key='id'", (name, name, name, category))


def focus(db, name, start, end):
    db.execute("INSERT INTO app_intervals(resource_class,start_ts,end_ts) VALUES(?,?,?)",
               (name, start, end))


def test_union(db):
    data = fixture("overlap")
    for n, (start, end) in enumerate(data["devices"]):
        for kind, label in (("a", "Game"), ("p", "active")):
            db.execute("INSERT INTO sync_history VALUES(?,?,1,?,?,?)",
                       (str(n)*32, kind, start, end, label))
    result = summary(db, Q, DAY)
    for field in ("appsMs", "presenceMs"):
        assert result[field] == data[field]


def test_sessions(db):
    data = fixture("sessions")
    add_app(db)
    for a, b in data["minutes"]:
        focus(db, "game", a*60000, b*60000)
    results = [sessions(db, replace(Q, gap_minutes=g), "game") for g in data["gaps"]]
    assert [len(r["items"]) for r in results] == data["counts"]
    first = results[-1]["items"][0]
    assert first["elapsedMs"] == data["elapsedMs"]
    assert first["activeMs"] == data["activeMs"]
    assert app_report(db, Q, "game")["longestMs"] == data["activeMs"]
    assert len(sessions(db, replace(Q, gap_minutes=3), "game")["items"]) == 2


def test_cross_midnight_and_sleep(db):
    add_app(db)
    focus(db, "game", DAY-H, DAY+H)
    focus(db, "game", DAY+H+1000, DAY+2*H)
    db.execute("INSERT INTO presence_intervals VALUES(1,'sleep',?,?)", (DAY+H, DAY+H+1000))
    query = Query(DAY, DAY*2, "UTC")
    page = sessions(db, query, "game", None, 1)
    assert page["nextCursor"] is not None
    item = sessions(db, query, "game", page["nextCursor"], 1)["items"][0]
    assert item["activeMs"] == H and item["elapsedMs"] == 2*H
    assert item["crossesBoundary"]


def test_calendar(db):
    for anchor, zone, expected in fixture("periods"):
        start, end = bounds("today", date.fromisoformat(anchor), zone)
        assert end-start == expected
    assert bounds("custom", (date(1970, 1, 1), date(1970, 1, 2)), "UTC") == (0, DAY*2)
    query = Query(*bounds("month", date(2024, 3, 5), "UTC"), "UTC", preset="month")
    now = query.start_ms+DAY*4+H
    start, end = compare_bounds(query, now)
    assert datetime.fromtimestamp(start/1000, timezone.utc).date() == date(2024, 2, 1)
    assert end-start == 4*DAY+H
    assert summary(db, query, now)["previous"]["percent"] is None


def test_rebuild(db):
    focus(db, "browser", DAY-H, DAY+H)
    db.commit()
    for zone in ("UTC", "Asia/Barnaul"):
        query = replace(Q, tz=zone)
        direct = summary(db, query, 2*DAY)
        while rebuild_chunk(db, 3, zone):
            pass
        assert summary(db, query, 2*DAY) == direct
        assert db.execute("SELECT SUM(duration_ms) FROM daily_totals WHERE tz=?", (zone,)).fetchone()[0] == 2*H
    db.execute("INSERT INTO sync_history VALUES('b','a',17,0,?,'Editor')", (H,))
    db.commit()
    while rebuild_chunk(db, 5, "UTC"):
        pass
    assert summary(db, Q, DAY*2)["appsMs"] == 2*H


def test_mode_switch(db):
    add_app(db)
    add_app(db, "browser", "browsers")
    data = fixture("games")
    for app in ("game", "browser"):
        focus(db, app, *data[app])
    db.execute("INSERT INTO presence_intervals VALUES(1,'active',0,?)", (4*H,))
    runtime = replace(Q, game_mode="runtime")
    unknown = summary(db, replace(runtime, category="games"), DAY)
    assert unknown["appsMs"] is None and unknown["coverage"] == "none"
    for table in ("game_runs", "game_coverage"):
        db.execute(f"INSERT INTO {table} SELECT value,1,'game',0,?,?,1 FROM sync_settings WHERE key='id'",
                   (5*H, 5*H))
    for mode in ("screen", "runtime"):
        result = summary(db, replace(Q, game_mode=mode), DAY)
        assert all(result[k] == v for k, v in data[mode].items())
    assert result["coverage"] == "partial"
    assert result["previous"]["percent"] is None


def test_cached_live_and_late_close(tmp_path):
    path = tmp_path / "live.db"
    store = Store(path)
    sync = SyncStore(path)
    device = "c"*32
    sync.save_device(dict(id=device, name="Laptop", os="Linux", observed=DAY+H,
                          live={"a": [1, DAY-H, DAY+H, "Editor"]}))
    db = store._conn
    assert summary(db, Q, 2*DAY)["appsMs"] == H
    sync.apply_batch(device, "a", [[1, DAY-H, DAY+2*H, "Editor"]])
    while rebuild_chunk(db, 1):
        pass
    for start in (0, DAY-H//2, DAY):
        query = Query(start, 2*DAY, "UTC")
        assert summary(db, query, 2*DAY) == summary(db, query, 2*DAY, cached=False)
    assert summary(db, Query(0, 2*DAY, "UTC"), 2*DAY)["appsMs"] == 3*H
    store.close()


def test_completed_month_compares_entire_previous_month():
    query = Query(*bounds("month", date(2025, 2, 1), "UTC"), "UTC", preset="month")
    assert compare_bounds(query, query.end_ms) == bounds("month", date(2025, 1, 1), "UTC")


def test_cache_overlap_and_coverage_without_runs(db):
    add_app(db)
    focus(db, "game", H, 3*H)
    focus(db, "game", 2*H, 4*H)
    db.execute("INSERT INTO game_coverage SELECT value,1,'game',0,?,?,1 FROM sync_settings WHERE key='id'",
               (DAY*3, DAY*3))
    db.commit()
    assert summary(db, Q, DAY)["appsMs"] == 3*H
    for zone in ("UTC", "Asia/Barnaul"):
        while rebuild_chunk(db, 3, zone):
            pass
        for mode in ("screen", "runtime"):
            query = Query(0, DAY*3, zone, game_mode=mode)
            assert summary(db, query, DAY*3) == summary(db, query, DAY*3, cached=False)
