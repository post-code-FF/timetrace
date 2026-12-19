import io

from PIL import Image

from timetrace import app_names, icons
from timetrace.backends.game_processes import ProcessObservation, match_process
from timetrace.service import Core


def test_theme_svg_and_wine_icon(tmp_path, monkeypatch):
    apps = tmp_path / "applications"
    apps.mkdir()
    (apps / "org.kde.konsole.desktop").write_text(
        "[Desktop Entry]\nName=Konsole\nExec=konsole\nIcon=terminal-fixture\n")
    (apps / "racer.desktop").write_text(
        "[Desktop Entry]\nName=Racer\nExec=wine /opt/racer.exe\nIcon=terminal-fixture\nCategories=Game;\n")
    directory = tmp_path / "icons/breeze/apps/64"
    directory.mkdir(parents=True)
    (directory / "terminal-fixture.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64">'
        '<rect width="64" height="64" fill="#cc3300"/></svg>')
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(icons, "data_dirs", lambda: [tmp_path])
    monkeypatch.setattr(app_names, "_default", app_names.AppNameResolver([], [apps]))
    for key in ("konsole", "org.kde.konsole", "racer.exe"):
        png = icons.icon_png(key, 48)
        assert png, key
        img = Image.open(io.BytesIO(png))
        assert img.size == (48, 48)
        assert img.convert("RGB").getpixel((24, 24)) == (204, 51, 0)


def test_native_and_steam_games_before_first_focus(tmp_path, monkeypatch):
    apps = tmp_path / "apps"
    apps.mkdir()
    for name in ("chess", "steam"):
        (apps / f"org.demo.{name}.desktop").write_text(
            f"[Desktop Entry]\nName={name.title()}\nExec=/usr/bin/{name}\nCategories=Game;\n")
    library = tmp_path / "steamapps"
    library.mkdir()
    for key, title in [(12, "Racer"), (13, "Proton Experimental")]:
        (library / f"appmanifest_{key}.acf").write_text(f'"name"  "{title}"')
    resolver = app_names.AppNameResolver([tmp_path], [apps])
    monkeypatch.setattr(app_names, "_default", resolver)
    assert resolver.is_game("org.demo.chess")
    assert resolver.is_game("steam_app_12")
    assert not resolver.is_game("steam_app_13")
    assert not resolver.is_game("steam")
    with Core(tmp_path/"data.db", headless=True) as core:
        def call(method, **params):
            return core.dispatch(dict(id=1, v=1, method=method, params=params))["result"]
        candidates = core.candidates()
        assert match_process("/usr/bin/chess", [], None, candidates)
        game = match_process("racer.exe", [], "12", candidates)
        assert game
        assert not call("catalog")["apps"]
        core.games.observe(1000, [ProcessObservation(3, 10, game)], True)
        core.games.observe(7201000, [], True)
        params = dict(startMs=0, endMs=8000000, tz="UTC", preset="all", category="games")
        report = call("summary", **params, gameMode="runtime")
        assert [(r["label"], r["lifetimeMs"]) for r in report["apps"]] == [("Racer",7200000)]
        assert call("summary", **params, gameMode="screen")["appsMs"] == 0
        call("edit", entity=game, field="category", value="utilities")
        assert not match_process("racer.exe", [], "12", core.candidates())


def test_wine_real_argv_and_proton_helpers():
    games = {"steam_app_42": "race", "race.exe": "race"}
    assert match_process("/bin/wine64-preloader", [r"C:\Games\race.exe"], None, games) == "race"
    for helper in ("steam-runtime-launcher-service", "steamwebhelper", "wineboot.exe", "Proton", "lutris", "gamescope"):
        assert match_process(helper, [], "42", games) is None


def test_launcher_preferred_over_hidden_url_handler(tmp_path):
    (tmp_path / "editor.UrlHandler.desktop").write_text(
        "[Desktop Entry]\nName=URL handler\nNoDisplay=true\nExec=editor --uri\n")
    (tmp_path / "editor.app.desktop").write_text(
        "[Desktop Entry]\nName=Editor\nExec=editor\nIcon=edit\n")
    resolver = app_names.AppNameResolver([], [tmp_path])
    assert resolver.display_name("editor") == "Editor"


def test_steam_cache_icon_without_shortcut(tmp_path, monkeypatch):
    folder = tmp_path / "appcache/librarycache/123456789"
    folder.mkdir(parents=True)
    Image.new("RGB", (32, 32), "orange").save(folder / ("a"*40 + ".jpg"))
    monkeypatch.setattr(app_names, "_default", app_names.AppNameResolver([tmp_path], []))
    monkeypatch.setattr(icons, "data_dirs", lambda: [tmp_path])
    png = icons.icon_png("steam_app_123456789")
    assert png
    assert Image.open(io.BytesIO(png)).size == (32, 32)


def test_list_view_lifetime_and_overlap(tmp_path):
    from timetrace.catalog import register
    with Core(tmp_path/"data.db", headless=True) as core:
        store = core.store
        def rows(**values):
            params = dict(startMs=0, endMs=500, tz="UTC", view="list")
            params.update(values)
            reply = core.dispatch(dict(id=1, v=1, method="summary", params=params))
            assert "error" not in reply, reply
            return reply["result"]
        with store.transaction():
            game = register(store._conn, store.device, "demo.exe", "Demo", "games")
            register(store._conn, store.device, "unused.exe", "Old", "games")
            for a,b in [(100,200), (150,250), (260,300)]:
                store.open_app_interval("demo.exe", None, a)
                store.close_open_app_interval(b)
            store.open_app_interval("code", None, 300)
            store.close_open_app_interval(350)
            store.open_presence_interval("active", 100)
            store.close_open_presence_interval(350)
        core.games.observe(100, [ProcessObservation(3, 10, game)], True)
        core.games.observe(480, [], True)
        daily = rows(startMs=180, endMs=320, gameMode="screen")
        assert (daily["appsMs"], daily["presenceMs"]) == (130,140)
        assert [(a["label"],a["lifetimeMs"]) for a in daily["apps"] if a["appsMs"]>0][0] == ("Demo",190)
        games = rows(preset="all", category="games", gameMode="runtime")
        assert [(a["label"],a["lifetimeMs"],a["lifetimeLastMs"]) for a in games["apps"]] == [
            ("Demo",380,480), ("Old",None,None)]


def test_desktop_game_launch_and_focus_aliases_are_one_game(tmp_path, monkeypatch):
    (tmp_path / 'org.example.Chess.desktop').write_text(
        '[Desktop Entry]\nName=Chess\nExec=chess\nCategories=Game;\n')
    monkeypatch.setattr(app_names, "_default", app_names.AppNameResolver([], [tmp_path]))
    with Core(tmp_path/"data.db", headless=True) as core:
        game = core.candidates()['chess']
        proc = ProcessObservation(4, 10, game)
        core.games.observe(100, [proc], True)
        core.store.open_app_interval('Chess', None, 130)
        core.store.close_open_app_interval(190)
        assert core.candidates()['chess'] == game
        core.games.observe(250, [], True)
        def report(mode):
            params = dict(startMs=0, endMs=500, tz="UTC", category="games", gameMode=mode)
            return core.dispatch(dict(id=1,v=1,method="summary",params=params))["result"]["apps"]
        assert [r["appsMs"] for r in report("screen")] == [60]
        assert [r["appsMs"] for r in report("runtime")] == [150]


def test_manual_game_matches_desktop_executable(tmp_path, monkeypatch):
    apps = tmp_path / "applications"
    apps.mkdir()
    (apps/'org.demo.Rally.desktop').write_text(
        '[Desktop Entry]\nName=Rally\nExec=/opt/rally64\nCategories=Utility;\n')
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(app_names, "_default", app_names.AppNameResolver([], [apps]))
    with Core(tmp_path/"data.db", headless=True) as core:
        core.store.open_app_interval("org.demo.Rally", None, 100)
        core.store.close_open_app_interval(200)
        sid = core.dispatch(dict(id=1,v=1,method="catalog",params={}))["result"]["apps"][0]["id"]
        core.dispatch(dict(id=2,v=1,method="edit",params=dict(entity=sid,field="category",value="games")))
        assert match_process("/opt/rally64", [], None, core.candidates()) == sid


def test_portproton_launcher_resolves_real_window_and_process(tmp_path, monkeypatch):
    folder = tmp_path / "The Last of Us Part I"
    folder.mkdir()
    icon = tmp_path / "Game Icon.png"
    Image.new("RGB", (64, 64), "red").save(icon)
    for name in ("launcher.exe", "tlou-i.exe", "tlou-i-l.exe", "crs-handler.exe", "unins000.exe"):
        (folder/name).touch()
    (tmp_path/"tlou.desktop").write_text(
        f'[Desktop Entry]\nName=The Last Of Us Part I\nCategories=Game\nIcon={icon}\n'
        f'Exec=env "/path/PortProton/start.sh" "{folder}/launcher.exe"\n')
    monkeypatch.setattr(app_names, "_default", app_names.AppNameResolver([], [tmp_path]))
    with Core(tmp_path/"data.db", headless=True) as core:
        core.store.open_app_interval("tlou-i.exe", "Одни из нас™: Часть I", 10)
        core.store.close_open_app_interval(120)
        candidates = core.candidates()
        game = match_process("wine64-preloader", [r"H:\The Last of Us Part I\tlou-i.exe"], None, candidates)
        assert game
        for helper in ("launcher.exe", "crs-handler.exe", "unins000.exe"):
            assert helper not in candidates
        assert candidates["tlou-i-l.exe"] == game
        core.games.observe(50, [ProcessObservation(3, 10, game)], True)
        core.games.observe(190, [], True)
        def read(method, **params):
            return core.dispatch(dict(id=1,v=1,method=method,params=params))["result"]
        row, = read("summary", view="list", startMs=0, endMs=500, tz="UTC",
                    preset="all", gameMode="runtime", category="games")["apps"]
        assert (row["label"], row["lifetimeMs"]) == ("The Last Of Us Part I", 140)
        assert read("catalog", icon=row["sourceId"])["dataUrl"].startswith("data:image/png;base64,")


def test_steam_nested_binary_and_ambiguous_names(tmp_path, monkeypatch):
    library = tmp_path / "steamapps"
    for number in (101, 102):
        binary = library / f"common/Game {number}/Binaries/Win64"
        binary.mkdir(parents=True)
        for name in ("shared.exe", f"Race{number}-Win64-Shipping.exe"):
            (binary/name).touch()
        (library/f"appmanifest_{number}.acf").write_text(f'"name" "Race {number}"\n"installdir" "Game {number}"')
    resolver = app_names.AppNameResolver([tmp_path], [])
    monkeypatch.setattr(app_names, "_default", resolver)
    assert resolver.display_name("Race101-Win64-Shipping.exe") == "Race 101"
    assert resolver.icon_name("race101-win64-shipping.exe") == "steam_icon_101"
    assert not resolver.is_game("shared.exe")
    assert resolver.is_game("steam_app_101")


def test_portproton_without_categories_and_ambiguous_launcher(tmp_path):
    for title in ("Racing", "Tennis"):
        folder = tmp_path/title
        folder.mkdir()
        (folder/"launcher.exe").touch()
        (folder/"game.exe").touch()
        (folder/f"{title}.exe").touch()
        (tmp_path/f"{title}.desktop").write_text(
            f'[Desktop Entry]\nName={title}\nExec=portproton "{folder}/launcher.exe"\nIcon={title}\n')
    resolver = app_names.AppNameResolver([], [tmp_path])
    assert not resolver.is_game("game.exe")
    assert resolver.is_game("tennis.exe")
    assert resolver.display_name("tennis.exe") == "Tennis"
    assert resolver.icon_name("racing.exe") == "Racing"


def test_steam_software_not_mistaken_for_game(tmp_path):
    library = tmp_path/"steamapps"
    library.mkdir()
    (library/"appmanifest_431960.acf").write_text('"name" "Wallpaper Engine"')
    assert not app_names.AppNameResolver([tmp_path], []).is_game("steam_app_431960")
