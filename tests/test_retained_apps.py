import base64
import io
import sys

import pytest
from PIL import Image

from timetrace import app_names, icons
from timetrace.backends.game_processes import ProcessObservation
from timetrace.catalog import register
from timetrace.service import Core
from timetrace.sync import extensions


def read(core, method, **params):
    return core.dispatch(dict(id=1, v=1, method=method, params=params))["result"]


def focus(store, name, start, end, title=None):
    store.open_app_interval(name, title, start)
    store.close_open_app_interval(end)


def test_uninstall_keeps_library_icons_and_public_labels(tmp_path, monkeypatch):
    folder = tmp_path / "applications"
    folder.mkdir()
    icon = tmp_path / "fixture.png"
    Image.new("RGB", (48, 48), "red").save(icon)
    for app, category in [("racer", "Game"), ("editor", "Utility")]:
        (folder/f"{app}.desktop").write_text(
            f"[Desktop Entry]\nName=My {app}\nExec={app}\nIcon={icon}\nCategories={category};\n")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(icons, "data_dirs", lambda: [tmp_path])
    monkeypatch.setattr(app_names, "_default", app_names.AppNameResolver([], [folder]))
    db = tmp_path/"data.db"
    with Core(db, headless=True) as core:
        focus(core.store, "racer", 0, 100, "private")
        focus(core.store, "editor", 100, 300, "private")
        core.collect_icons()
    icon.unlink()
    for entry in folder.iterdir():
        entry.unlink()
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path/"empty"))
    monkeypatch.setattr(app_names, "_default", app_names.AppNameResolver([], []))
    with Core(db, headless=True) as core:
        core.collect_icons()
        rows = read(core, "summary", view="list", startMs=0, endMs=500, tz="UTC")["apps"]
        assert [(a["label"], a["category"], a["lifetimeMs"]) for a in rows] == [
            ("My editor", "uncategorized", 200), ("My racer", "games", 100)]
        for row in rows:
            url = read(core, "catalog", icon=row["sourceId"])["dataUrl"]
            assert url
            image = Image.open(io.BytesIO(base64.b64decode(url.split(",")[1])))
            assert image.getpixel((64,64)) == (255,0,0,255)
        assert [x[-1] for x in core.replica._local_intervals("a", 0)] == ["My racer", "My editor"]
        packet, = extensions.outgoing(core.store._conn, "hub", {}, {"sources"})
        assert [x[-1] for x in packet["rows"]] == ["My racer", "My editor"]


def test_legacy_steam_aliases_stay_together_after_uninstall(tmp_path, monkeypatch):
    folder = tmp_path/"steamapps/common/Rally"
    folder.mkdir(parents=True)
    (folder/"rally.exe").touch()
    (tmp_path/"steamapps/appmanifest_123.acf").write_text('"name" "Rally"\n"installdir" "Rally"')
    monkeypatch.setattr(app_names, "_default", app_names.AppNameResolver([tmp_path], []))
    path = tmp_path/"data.db"
    with Core(path, headless=True) as core:
        conn = core.store._conn
        with conn:
            conn.executemany("INSERT INTO app_intervals VALUES(?,?,NULL,?,?)",
                             [(1,"steam_app_123",0,100), (2,"rally.exe",100,300)])
    with Core(path, headless=True) as core:
        assert len(read(core, "catalog")["apps"]) == 1
    monkeypatch.setattr(app_names, "_default", app_names.AppNameResolver([], []))
    with Core(path, headless=True) as core:
        row, = read(core, "summary", view="list", startMs=0, endMs=500, tz="UTC")["apps"]
        assert (row["label"], row["category"], row["lifetimeMs"]) == ("Rally","games",300)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Proton")
def test_repair_only_confirmed_proton_focus_keeps_both_clocks(tmp_path):
    path = tmp_path/"history.db"
    title = "Одни из нас™: Часть I"
    with Core(path, headless=True) as core:
        store = core.store
        sid = register(store._conn, store.device, "tlou-i.exe", "The Last Of Us Part I", "games")
        with store._conn as conn:
            conn.executemany("INSERT INTO app_intervals VALUES(?,?,?,?,?)", [
                (1,"tlou-i.exe",title,0,10000),
                (2,"steam_proton",title,19000,45000),
                (3,"fixture-browser",title,45000,50000),
                (4,"steam_proton",r"H:\Game\launcher.exe",50000,50008),
                (5,"steam_proton",title,50008,71000),
                (6,"steam_proton","Unrelated",85000,90000)])
            conn.execute("INSERT INTO game_runs VALUES(?,1,?,20000,70000,70000,1)", (store.device,sid))
    for _ in range(2):
        with Core(path, headless=True) as core:
            params = dict(startMs=0, endMs=100000, tz="UTC")
            rows = read(core, "summary", view="list", **params)["apps"]
            assert {a["label"]:a["appsMs"] for a in rows} == {
                "The Last Of Us Part I":56992, "fixture-browser":5000, "steam_proton":5008}
            assert read(core, "summary", view="list", preset="all", gameMode="runtime",
                        category="games", **params)["appsMs"] == 50000
            assert [r["appId"] for r in read(core,"timeline",**params)["intervals"]
                    if "appId" in r].count(sid) == 3


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Proton")
def test_proton_focus_before_first_process_sample(tmp_path):
    with Core(tmp_path/"data.db", headless=True) as core:
        store = core.store
        sid = register(store._conn, store.device, "rally.exe", "Rally", "games")
        t = core.tracker._last_ts
        event = core.tracker._queue.put
        event(("window", "steam_proton", "Rally", t))
        obs = [ProcessObservation(3, t, sid)]
        event(("games", obs, True, t+1000, t+1000))
        event(("window", "fixture-browser", "Rally", t+5000))
        event(("window", "GE-Proton10-4", "Rally", t+6000))
        event(("window", "", None, t+8000))
        core.tracker.process_pending_events()
        assert store._conn.execute("SELECT resource_class,end_ts-start_ts FROM app_intervals").fetchall() == [
            ("rally.exe",5000),("fixture-browser",1000),("rally.exe",2000)]


def test_short_offline_launch_archives_icon_before_first_sync_cycle(tmp_path, monkeypatch):
    folder = tmp_path/"pixmaps"
    folder.mkdir()
    icon = folder/"tt-offline-test.png"
    Image.new("RGB", (36, 36), "green").save(icon)
    monkeypatch.setattr(icons, "data_dirs", lambda: [tmp_path])
    path = tmp_path/"local.db"
    with Core(path, headless=True) as core:
        focus(core.store, "tt-offline-test", 1, 200)
    icon.unlink()
    with Core(path, headless=True) as core:
        row, = read(core, "catalog")["apps"]
        assert read(core, "catalog", icon=row["sourceId"])["dataUrl"]


def test_wrapper_is_never_an_installed_game_alias(tmp_path):
    (tmp_path/"rally.desktop").write_text(
        "[Desktop Entry]\nName=Rally\nExec=wine /games/rally.exe\nCategories=Game;\nStartupWMClass=steam_proton\n")
    aliases = app_names.AppNameResolver([], [tmp_path]).installed_games()
    assert aliases["rally.exe"] == "rally.exe"
    assert "steam_proton" not in aliases


def test_unfocused_game_keeps_icon_and_runtime_after_removal(tmp_path, monkeypatch):
    folder = tmp_path/"apps"
    folder.mkdir()
    icon = tmp_path/"game.png"
    Image.new("RGB", (36, 36), "green").save(icon)
    (folder/"game.desktop").write_text(
        f"[Desktop Entry]\nName=Race\nExec=wine /games/race.exe\nIcon={icon}\nCategories=Game;\n")
    monkeypatch.setattr(app_names, "_default", app_names.AppNameResolver([], [folder]))
    path = tmp_path/"data.db"
    with Core(path, headless=True) as core:
        game = core.candidates()["race.exe"]
        core.games.observe(1000, [ProcessObservation(3, 10, game)], True)
        core.games.observe(61000, [], True)
    icon.unlink()
    monkeypatch.setattr(app_names, "_default", app_names.AppNameResolver([], []))
    with Core(path, headless=True) as core:
        row, = read(core, "summary", view="list", startMs=0, endMs=80000, tz="UTC",
                    preset="all", gameMode="runtime", category="games")["apps"]
        assert (row["label"], row["lifetimeMs"]) == ("Race", 60000)
        assert read(core, "catalog", icon=game)["dataUrl"]
