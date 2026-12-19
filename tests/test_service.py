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


def test_remote_icon_and_settings(tmp_path):
    import base64
    from hashlib import sha256
    from timetrace.catalog import register
    with Core(tmp_path/"data.db", headless=True) as core:
        with core.store.transaction():
            conn = core.store._conn
            device = "1" * 32
            source = register(conn, device, "sample", "Game", "games")
            raw = b"\x00\x00\xff\xff" * 128**2
            conn.execute("INSERT INTO icons128(device,source_id,hash,pixels) VALUES(?,?,?,?)",
                         (device, source, sha256(raw).hexdigest(), raw))
        data = core.dispatch(request("catalog", {"icon":source}))["result"]["dataUrl"]
        assert base64.b64decode(data.split(",")[1]).startswith(b"\x89PNG")
        assert "error" in core.dispatch(request("settings", {"idleMinutes":0}))
        result = core.dispatch(request("settings", {"idleMinutes":8}))["result"]
        assert result["idleMinutes"] == 8


def test_icon_collection_roundtrip_and_v1_fallback(tmp_path, monkeypatch):
    from PIL import Image
    from timetrace import icons
    from timetrace.sync import extensions
    from timetrace.catalog import register
    import base64

    directory = tmp_path / "pixmaps"
    directory.mkdir()
    Image.new("RGBA", (100, 50), "red").save(directory/"sample.png")
    monkeypatch.setattr(icons, "data_dirs", lambda: [tmp_path])
    with Core(tmp_path/"local.db", headless=True) as local, Core(tmp_path/"peer.db", headless=True) as peer:
        local.store.open_app_interval("sample", None, 100)
        local.store.close_open_app_interval(120)
        local.collect_icons()
        local.collect_icons()
        device = local.store.device
        with peer.store.transaction():
            conn = peer.store._conn
            sid = register(conn, device, "sample", "sample")
            packets = list(extensions.outgoing(local.store._conn, "hub", {}, {"icons128"}))
            assert len(packets) == 1 and packets[0]["cursor"] == 1
            extensions.accept(conn, "hub", packets[0], device)
        def received():
            url = peer.dispatch(request("catalog", {"icon":sid}))["result"]["dataUrl"]
            return Image.open(io.BytesIO(base64.b64decode(url.split(",")[1]))) if url else None
        image = received()
        assert image.size == (128, 128)
        assert image.getpixel((64,64)) == (255,0,0,255) and image.getpixel((1,1))[3] == 0
        with conn:
            conn.execute("UPDATE icons128 SET hash='invalid'")
        assert received() is None
        with conn:
            peer.replica._save_icons(conn, device, local.replica.icons(device))
        assert received().size == (24, 24)


def test_atomic_edits_and_request_limits(tmp_path):
    with Core(tmp_path/"db", headless=True) as core:
        core.store.open_app_interval("firefox", None, 1)
        app = core.dispatch(request("catalog"))["result"]["apps"][0]
        edits = [dict(entity=app["id"],field="label",value="Test"),
                 dict(entity=app["id"],field="category",value="unknown")]
        assert "error" in core.dispatch(request("edit", {"changes":edits}))
        assert core.dispatch(request("catalog"))["result"]["apps"][0]["label"] != "Test"
        edits[1]["value"] = "games"
        assert "result" in core.dispatch(request("edit", {"changes":edits}))
        assert core.dispatch(request("catalog"))["result"]["apps"][0]["category"] == "games"
        for patch in ({"gapMinutes":525601}, {"preset":"unknown"}, {"category":"x"*129}):
            assert core.dispatch(request("summary", dict(startMs=0,endMs=2,tz="UTC",**patch)))["error"]["code"] == "invalid_params"


def test_legacy_config_and_autostart_are_local(tmp_path, monkeypatch):
    if not sys.platform.startswith("linux"):
        import pytest
        pytest.skip("Linux desktop file")
    from timetrace import paths
    from timetrace.config import save_config, Config
    from timetrace import service
    from timetrace.backends.idle_base import NullIdleBackend
    from timetrace.backends.window_base import NullActiveWindowBackend
    monkeypatch.setattr(service, "desktop_backends", lambda: dict(
        idle_backend=NullIdleBackend(), window_backend=NullActiveWindowBackend()))
    monkeypatch.setattr(paths, "config_file_path", lambda: tmp_path/"config.toml")
    monkeypatch.setattr(paths, "autostart_file_path", lambda: tmp_path/"autostart.desktop")
    save_config(paths.config_file_path(), Config(theme="light", idle_threshold_minutes=12))
    with Core(tmp_path/"data.db") as core:
        data = core.dispatch(request("settings"))["result"]
        assert data["theme"] == "light" and data["idleMinutes"] == 12
        assert "error" in core.dispatch(request("settings", {"autostart":"true"}))
        assert core.dispatch(request("settings", {"autostart":True}))["result"]["autostart"]
        assert "--minimized" in paths.autostart_file_path().read_text()
        assert "error" in core.dispatch(request("settings", {"autostart":False,"gapMinutes":-1}))
        assert paths.autostart_file_path().exists()
        assert not core.dispatch(request("settings", {"autostart":False}))["result"]["autostart"]
        core.dispatch(request("settings", {"theme":"dark"}))
    with Core(tmp_path/"data.db") as core:
        assert core.dispatch(request("settings"))["result"]["theme"] == "dark"


def test_read_backpressure_keeps_status_responsive(tmp_path, monkeypatch):
    from timetrace import service
    release = threading.Event()
    def blocked(*args):
        release.wait(1)
        return {}
    monkeypatch.setattr(service, "summary", blocked)
    class Responses(io.StringIO):
        def write(self, text):
            if json.loads(text).get("id") == 100:
                release.set()
            return super().write(text)
    out = Responses()
    frames = [request("summary", dict(startMs=0,endMs=1,tz="UTC"), n) for n in range(90)]
    frames.append(request("status", seq=100))
    run_service(io.StringIO("".join(json.dumps(f)+"\n" for f in frames)),
                out, path=tmp_path/"test.db", headless=True)
    replies = [json.loads(line) for line in out.getvalue().splitlines()]
    assert sorted(r["id"] for r in replies) == list(range(90))+[100]
    assert any(r.get("error", {}).get("code") == "busy" for r in replies)
    assert next(r for r in replies if r["id"] == 100)["result"]["recording"]


def test_merge_preview_does_not_double_count_overlapping_runs(tmp_path):
    from timetrace.catalog import register
    with Core(tmp_path/"data.db", headless=True) as core:
        with core.store.transaction():
            conn = core.store._conn
            device = core.store.device
            ids = []
            for n in (1, 2):
                sid = register(conn, device, str(n), "Game", "games")
                ids.append(sid)
                for table in ("game_runs", "game_coverage"):
                    conn.execute(f"INSERT INTO {table} VALUES(?,?,?,?,?,?,1)",
                                 (device, n, sid, n*100, n*100+200, n*100+200))
        core.dispatch(request("settings", {"gameMode":"runtime"}))
        preview = {"sources":ids, "category":"games"}
        result = core.dispatch(request("catalog", {"previewMerge":preview}))
        assert result["result"]["lifetimeMs"] == 300
        assert len(core.dispatch(request("catalog"))["result"]["apps"]) == 2
        assert "error" in core.dispatch(request("catalog", {"previewMerge":dict(preview, sources=[ids[0]]*2)}))


def test_invitation_shows_address_and_prevents_parallel_pair(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from timetrace.sync import network
    monkeypatch.setattr(network, "local_ipv4_addresses", lambda: ["192.0.2.10"])
    with Core(tmp_path/"data.db", headless=True) as core:
        core.sync = SimpleNamespace(hub=SimpleNamespace(invite=lambda:"123456"*4, digest="a"*64),
                                    close=lambda:None, status="")
        result = core.dispatch(request("sync", {"action":"invite"}))["result"]
        assert result == {"code":"123456"*4, "addresses":["192.0.2.10"]}
        core.sync.hub = None
        core.sync.status = "Подключение…"
        assert core.dispatch(request("sync"))["result"]["pairing"]
        assert core.dispatch(request("sync", {"action":"host"}))["error"]["code"] == "busy"


def test_bulk_category_includes_all_selected_devices(tmp_path):
    from timetrace.service import Core
    from timetrace.catalog import register, catalog
    with Core(tmp_path/"bulk.db", headless=True) as core:
        conn = core.store._conn
        ids = [register(conn, core.store.device if i%2 else "a"*32, f"app{i}", f"App {i}") for i in range(24)]
        conn.commit()
        result = core.dispatch(dict(id=1, v=1, method="edit", params=dict(apps=ids, category="media")))
        assert "error" not in result, result
        assert {r["category"] for r in catalog(conn)["apps"]} == {"media"}
        assert conn.execute("SELECT count(*) FROM change_log").fetchone()[0] == 24
