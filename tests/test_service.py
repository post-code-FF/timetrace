import io
import json
import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

from timetrace.service import Core, run_service


def request(method, params=None, seq=1):
    return dict(v=1, id=seq, method=method, params=params or {})


def test_service_lifetime(tmp_path):
    path = tmp_path / "test.db"
    output = io.StringIO()
    stream = io.StringIO("invalid\n" + json.dumps(request("status")) + "\n")
    assert run_service(stream, output, path=path, headless=True) == 0
    results = [json.loads(line) for line in output.getvalue().splitlines()]
    assert results[0]["error"]["code"] == "invalid_request"
    assert results[1]["result"]["recording"]
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM presence_intervals WHERE end_ts IS NULL").fetchone()[0] == 0
        assert db.execute("SELECT value FROM tracking_state WHERE key='heartbeat'").fetchone()


def test_service_concurrent_queries(tmp_path, monkeypatch):
    from timetrace import service
    started, stop = threading.Event(), threading.Event()

    def slow(*args):
        started.set()
        stop.wait(3)
        return {"appsMs": 50}

    monkeypatch.setattr(service, "summary", slow)
    with Core(tmp_path/"data.db", headless=True) as core, ThreadPoolExecutor(1) as pool:
        future = pool.submit(core.dispatch, request("summary", {"startMs":0,"endMs":100,"tz":"UTC"}, 20))
        assert started.wait(1)
        core.tick()
        assert not stop.is_set() and not future.done(), "Запись ждала завершения отчёта"
        assert core.dispatch(request("status", seq=21))["id"] == 21
        stop.set()
        assert future.result() == {"id":20, "result":{"appsMs":50}}


def test_no_qt_import(tmp_path):
    code = """
import sys
from pathlib import Path
from timetrace.service import Core
from timetrace.backends import window_factory
if sys.platform.startswith("linux"):
    from timetrace.backends.session_gnome import GnomeSessionBackend
    from timetrace.backends.session_cinnamon import CinnamonSessionBackend
    GnomeSessionBackend()
    CinnamonSessionBackend()
with Core(Path(sys.argv[1]), headless=True) as core:
    core.tick()
    assert not any(mod.startswith("PySide6") for mod in sys.modules)
"""
    subprocess.run([sys.executable, "-c", code, str(tmp_path/"test.db")], check=True)


def test_ui_contract(tmp_path):
    with Core(tmp_path/"test.db", headless=True) as core:
        def call(method, params=None):
            return core.dispatch(request(method, params))["result"]
        core.store.open_app_interval("firefox", "SECRET", 100)
        core.store.close_open_app_interval(120)
        settings = call("settings", {"gameMode":"runtime", "accent":"#abcdef", "gapMinutes":5})
        assert settings["gameMode"] == "runtime" and settings["gapMinutes"] == 5
        row = call("catalog")["apps"][0]
        call("edit",dict(field="label",entity=row["id"],value="Browser"))
        params = dict(startMs=0,endMs=200,tz="UTC")
        assert call("summary",params)["apps"][0]["label"] == "Browser"
        assert call("app",dict(**params,appId=row["id"]))["appsMs"] == 20
        assert "SECRET" not in json.dumps(call("timeline",params))
        assert "error" in core.dispatch(request("settings",{"sql":"SELECT 1"}))
        assert "error" in core.dispatch(request("edit",{"entity":"app","field":"time","value":2}))
        assert call("catalog",{"icon":"/etc/passwd"})["dataUrl"] is None


def test_game_clock_never_replaces_daily_focus(tmp_path):
    from timetrace.backends.game_processes import ProcessObservation
    from timetrace.catalog import register
    hour = 3600000
    with Core(tmp_path/"data.db", headless=True) as core:
        store = core.store
        with store.transaction():
            game = register(store._conn, store.device, "game.exe", "Game", "games")
            store.open_app_interval("game.exe", "private title", 0)
            store.close_open_app_interval(3 * hour)
            store.open_app_interval("firefox", None, 3 * hour)
            store.close_open_app_interval(4 * hour)
        core.games.observe(0, [ProcessObservation(3, 0, game)], True)
        core.games.observe(5 * hour, [], True)
        params = dict(startMs=0, endMs=5 * hour, tz="UTC", devices=[store.device])
        screen = core.dispatch(request("summary", params))["result"]
        assert screen["appsMs"] == 4 * hour
        timeline = core.dispatch(request("timeline", params))["result"]["intervals"]
        assert len(timeline) == 2 and timeline[0]["endMs"] == 3 * hour
        assert timeline[0]["appId"] == game
        core.dispatch(request("settings", {"gameMode":"runtime"}))
        runtime = core.dispatch(request("summary", params))["result"]
        assert runtime["appsMs"] == 6 * hour
        assert runtime["presenceMs"] == screen["presenceMs"]
        assert core.dispatch(request("timeline", params))["result"]["intervals"] == timeline
    with Core(tmp_path/"data.db", headless=True) as core:
        assert core.dispatch(request("settings"))["result"]["gameMode"] == "runtime"


def test_icons(tmp_path, monkeypatch):
    from PIL import Image
    from timetrace import icons
    directory = tmp_path / "icons/hicolor/128x128/apps"
    directory.mkdir(parents=True)
    Image.new("RGBA", (100, 50), "red").save(directory/"sample.png")
    monkeypatch.setattr(icons, "data_dirs", lambda:[tmp_path])
    assert Image.open(io.BytesIO(icons.icon_png("sample", 64))).size == (64, 32)
    assert not icons.icon_png("../sample", 64)
    assert not icons.icon_png("sample", 8192)


def test_settings_rollback_and_untrusted_frames(tmp_path):
    with Core(tmp_path/"data.db", headless=True) as core:
        assert "error" in core.dispatch(request("settings", {"accent":"#ff00ff","gapMinutes":-1}))
        assert core.dispatch(request("settings"))["result"]["accent"] != "#ff00ff"
        assert "error" in core.dispatch(request("timeline", {"startMs":0,"endMs":10**11,"tz":"UTC"}))
        assert "error" in core.dispatch(request("catalog", {"icon":"xxx","path":"/etc/passwd"}))
    frames = "x"*1100000+"\n"+json.dumps(request("status", seq=87))+"\n"
    out = io.StringIO()
    run_service(io.StringIO(frames), out, path=tmp_path/"test.db", headless=True)
    bad, good = map(json.loads, out.getvalue().splitlines())
    assert bad["error"]["code"] == "invalid_request" and good["id"] == 87
