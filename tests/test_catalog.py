import json
from pathlib import Path

import pytest

from timetrace.catalog import catalog, edit, identify, preview_split, refine, register
from timetrace.db import Store
from timetrace.statistics.reports import Query, summary

DATA = json.loads(Path("contracts/fixtures/catalog.json").read_text())
QUERY = Query(0, 100, "UTC")


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path / "catalog.db")
    for n, name in enumerate(DATA["sources"]):
        store.open_app_interval(name, None, n*10)
        store.close_open_app_interval(n*10+10)
        register(store._conn, store.device, name, name)
    store._conn.commit()
    yield store
    store.close()


def change(store, field, value, entity=None):
    return edit(store._conn, dict(entity=entity or identify(store.device, "first"),
                                  field=field, value=value))


def test_tags_union(store):
    change(store, "tags", DATA["tags"])
    assert summary(store._conn, Query(0, 100, "UTC", tags=tuple(DATA["tags"])), 100)["appsMs"] == 10


def test_manual_override(store):
    change(store, "category", "games")
    register(store._conn, store.device, "first", "Renamed", "office")
    assert summary(store._conn, Query(0, 100, "UTC", category="games"), 100)["appsMs"] == 10
    change(store, "definition", {"name":"Работа","color":"#aabbcc","icon":"work"}, "work")
    change(store, "category", "work")
    change(store, "definition", None, "work")
    assert len(catalog(store._conn)["categories"]) == 12
    with pytest.raises(ValueError):
        change(store, "definition", None, "uncategorized")


def test_old_label_split(store):
    db = store._conn
    remote = "b"*32
    for i in (1, 2):
        db.execute("INSERT INTO sync_history VALUES(?,'a',?,?,?,'Same')", (remote, i, 10*i, 10*i+10))
    change(store, "category", "games", identify(remote, "Same"))
    for i in (1, 2):
        refine(db, remote, i, identify(remote, str(i)), f"Game {i}")
    result = summary(db, Query(0, 100, "UTC", devices=(remote,), category="games"), 100)
    assert result["appsMs"] == 20
    assert {row["label"] for row in result["apps"] if row["appsMs"]} == {"Game 1", "Game 2"}
    assert len([r for r in catalog(db)["apps"] if r.get("review")]) == 2
    assert all(r["label"] != "Same" for r in catalog(db)["apps"])


@pytest.mark.parametrize("mode,expected", [("restore", "office"), ("inherit", "games"), ("custom", "media")])
def test_group_roundtrip(store, mode, expected):
    db = store._conn
    ids = [identify(store.device, name) for name in DATA["sources"]]
    change(store, "category", "office")
    change(store, "merge", {"sources":ids}, "demo")
    change(store, "category", "games", "demo")
    assert len(preview_split(db, "demo")["sources"]) == 2
    assert summary(db, QUERY, 100)["apps"][0]["appsMs"] == 20
    change(store, "split", {"mode":mode, "custom":{s:{"category":"media"} for s in ids}}, "demo")
    rows = {r["id"]:r for r in summary(db, QUERY, 100)["apps"]}
    assert rows[ids[0]]["category"] == expected
    assert sum(r["appsMs"] for r in rows.values()) == 20
    assert db.execute("SELECT COUNT(*) FROM split_sources").fetchone()[0] == 2


def test_local_game_evidence(tmp_path):
    from timetrace.app_names import AppNameResolver
    (tmp_path / "racer.desktop").write_text(
        "[Desktop Entry]\nName=Race\nCategories=Game;\nExec=steam steam://rungameid/100\n")
    (tmp_path / "tool.desktop").write_text(
        "[Desktop Entry]\nName=Tool\nCategories=Utility;\nExec=steam steam://rungameid/200\n")
    resolver = AppNameResolver([], [tmp_path])
    assert resolver.is_game("steam_app_100")
    assert not resolver.is_game("steam_app_200")
    assert not resolver.is_game("steam_app_999")


def test_merge_overlap_and_revert(store):
    db = store._conn
    ids = [identify(store.device, name) for name in DATA["sources"]]
    for i, sid in enumerate(ids, 1):
        for table in ("game_runs", "game_coverage"):
            db.execute(f"INSERT INTO {table} VALUES(?,?,?,?,?,?,1)", (store.device,i,sid,i*10,50,50))
    change(store, "merge", {"sources":ids,"category":"games"}, "demo")
    query = Query(0, 100, "UTC", game_mode="runtime")
    assert summary(db, query, 100)["appsMs"] == 40
    with pytest.raises(ValueError):
        change(store, "split", {"mode":"custom", "custom":{sid:{"category":"unknown"} for sid in ids}}, "demo")
    assert summary(db, query, 100)["appsMs"] == 40


def test_split_only_selected_and_group_reuse(store):
    ids = [identify(store.device, name) for name in DATA["sources"]]
    change(store, "category", "office", ids[1])
    change(store, "merge", {"sources":ids}, "demo")
    change(store, "category", "games", "demo")
    with pytest.raises(ValueError):
        change(store, "merge", {"sources":ids}, "other")
    change(store, "split", {"mode":"custom", "sources":ids[:1],
                            "custom":{ids[0]:{"category":"media"}}}, "demo")
    rows = {r["id"]:r["category"] for r in catalog(store._conn)["apps"]}
    assert rows == {ids[0]:"media", ids[1]:"office"}
    change(store, "category", "office", ids[0])
    change(store, "merge", {"sources":ids}, "demo")
    assert catalog(store._conn)["apps"][0]["category"] == "office"


def test_group_coverage_missing_on_second_device(store):
    db = store._conn
    remote = "b"*32
    local = identify(store.device, "first")
    other = register(db, remote, "other", "Other", "games")
    change(store, "merge", {"sources":[local,other], "category":"games"}, "group")
    db.execute("INSERT INTO game_coverage VALUES(?,1,?,0,100,100,1)", (store.device,local))
    db.execute("INSERT INTO game_runs VALUES(?,1,?,0,50,50,1)", (store.device,local))
    result = summary(db, Query(0,100,"UTC",game_mode="runtime"), 100)
    game = next(app for app in result["apps"] if app["id"] == "group")
    assert game["appsMs"] == 50 and game["coverage"] == "partial"
    assert game["devices"][remote]["appsMs"] is None
    assert game["devices"][remote]["lifetimeMs"] is None
