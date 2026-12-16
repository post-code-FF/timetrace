import pytest

from timetrace.backends.game_processes import ProcessObservation, match_process
from timetrace.db import Store
from timetrace.tracking.game_runs import GameTracker

GAME = ProcessObservation(10, 0, "game")
MIN = 60_000


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path / "test.db")
    yield store
    store.close()


def runs(store, table="game_runs"):
    return list(store._conn.execute(f"SELECT start_ts,end_ts FROM {table} ORDER BY id"))


def test_two_clocks(store):
    tracker = GameTracker(store, lambda: {"game"})
    tracker.observe(0, [GAME], True)
    store.open_presence_interval("active", 0)
    store.open_app_interval("game", None, 0)
    store.close_open_app_interval(180 * MIN)
    store.open_app_interval("browser", None, 180 * MIN)
    store.close_open_app_interval(240 * MIN)
    store.close_open_presence_interval(240 * MIN)
    tracker.observe(300 * MIN, [], True)
    assert runs(store) == [(0, 300 * MIN)]
    assert [r.end_ts - r.start_ts for r in store.app_intervals_for_day(0, 300 * MIN, 300 * MIN)] == [
        180 * MIN, 60 * MIN]
    assert store.presence_intervals_for_day(0, 300 * MIN, 300 * MIN)[0].end_ts == 240 * MIN


def test_process_identity(store):
    tracker = GameTracker(store, lambda: {"game"})
    second = ProcessObservation(11, 1, "game")
    tracker.observe(1, [GAME], True)
    tracker.observe(2, [GAME, second], True)
    tracker.observe(3, [second], True)
    tracker.observe(5, [ProcessObservation(11, 4, "game")], True)
    tracker.observe(6, [], True)
    assert runs(store) == [(1, 3), (5, 6)]


def test_sleep_recovery(store):
    tracker = GameTracker(store, lambda: {"game"})
    tracker.observe(1, [GAME], True)
    tracker.observe(5, [GAME], True)
    tracker.observe(10, [], False)
    tracker.observe(20, [GAME], True)
    tracker.stop(25)
    tracker.observe(100, [GAME], True)
    tracker.observe(110, [GAME], True)
    store.reconcile_open_intervals_on_startup(1000)
    assert runs(store) == runs(store, "game_coverage") == [(1, 5), (20, 25), (100, 110)]


def test_launcher_only():
    games = {"steam_app_99": "game", "quest.exe": "wine", "steam.exe": "launcher"}
    for exe in ("steam.exe", "game-launcher.exe", "updater", "wine64", "steamwebhelper"):
        assert match_process(exe, [], "99", games) is None
    assert match_process("quest.exe", [], None, games) == "wine"
    assert match_process("wine64", ["wine64", "Z:\\foo\\quest.exe"], None, games) == "wine"
    assert match_process("quest.exe", [], "99", games) == "game"
    assert match_process("unknown.exe", [], "41", games) is None


def test_coordinator_drops_sample_taken_before_wake(store):
    from timetrace.backends.idle_base import NullIdleBackend
    from timetrace.backends.window_base import NullActiveWindowBackend
    from timetrace.tracking.coordinator import TrackingCoordinator

    class Monitor:
        def start(self, callback):
            self.emit = callback

        def stop(self):
            pass

    monitor = Monitor()
    times = iter([1, 200])
    core = TrackingCoordinator(store, NullIdleBackend(), NullActiveWindowBackend(), 60_000,
                               clock=lambda: next(times), game_tracker=GameTracker(store, lambda: {"game"}),
                               game_monitor=monitor)
    core.start()
    monitor.emit(5, [GAME], True)
    core._queue.put(("sleep", 10))
    core._queue.put(("wake", 100))
    monitor.emit(9, [GAME], True)
    monitor.emit(130, [GAME], True)
    core.stop()
    assert runs(store) == [(5, 10), (130, 200)]


def test_proton_and_denied_snapshot(monkeypatch, store):
    import psutil
    from timetrace.backends.game_processes import snapshot

    games = {"steam_app_99": "game", "quest.exe": "wine"}
    assert match_process("/usr/bin/python3", ["python3", "proton", "run", "quest.exe"], "99", games) is None

    class Invisible:
        def name(self):
            return "wine64"

        def exe(self):
            return "/bin/wine64"

        def cmdline(self):
            raise psutil.AccessDenied(1)

    monkeypatch.setattr(psutil, "process_iter", lambda: [Invisible()])
    assert snapshot(games) == ([], False)
    tracker = GameTracker(store, lambda: {"game", "wine"})
    tracker.observe(0, [GAME], True)
    tracker.observe(10, [GAME], False)
    tracker.observe(20, [], False)
    assert runs(store) == [(0, 10)]


def test_native_steam_visibility(monkeypatch):
    import psutil
    from timetrace.backends.game_processes import snapshot

    class Native:
        def name(self):
            return "dota2"

        def exe(self):
            return "/games/dota2"

        def environ(self):
            raise psutil.AccessDenied(1)

    monkeypatch.setattr(psutil, "process_iter", lambda: [Native()])
    assert snapshot({"steam_app_99": "game"}) == ([], False)
