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


def test_focused_game_survives_desktop_idle_but_not_focus_loss_or_lock(store):
    from timetrace.backends.idle_base import NullIdleBackend
    from timetrace.backends.window_base import NullActiveWindowBackend
    from timetrace.tracking.coordinator import TrackingCoordinator
    from timetrace.statistics.intervals import identify
    sid = identify(store.device, "race.exe")
    tracker = GameTracker(store, lambda: {sid})
    core = TrackingCoordinator(store, NullIdleBackend(), NullActiveWindowBackend(), 5 * MIN,
                               clock=lambda: 0, game_tracker=tracker)
    core.start()
    core._queue.put(("window", "race.exe", None, 1))
    core._queue.put(("games", [ProcessObservation(3, 0, sid)], True, 2, 2))
    core._queue.put(("idle", 5 * MIN))
    core._queue.put(("window", "browser", None, 110 * MIN))
    core._queue.put(("window", "race.exe", None, 115 * MIN))
    core._queue.put(("session", True, True, 120 * MIN))
    core._queue.put(("games", [], True, 130 * MIN, 130 * MIN))
    core.process_pending_events()
    assert runs(store) == [(2, 130 * MIN)]
    assert runs(store, "app_intervals") == [(1, 110 * MIN), (115 * MIN, 120 * MIN)]


def test_gamepad_resumes_then_expires_even_while_game_keeps_running(store):
    from timetrace.backends.idle_base import NullIdleBackend
    from timetrace.backends.window_base import NullActiveWindowBackend
    from timetrace.tracking.coordinator import TrackingCoordinator
    from timetrace.statistics.intervals import identify
    sid = identify(store.device, "race.exe")
    class Pad:
        active = False
        def poll(self):
            return self.active
        def close(self):
            pass
    pad = Pad()
    now = 0
    core = TrackingCoordinator(store, NullIdleBackend(), NullActiveWindowBackend(), 5 * MIN,
                               clock=lambda: now, game_tracker=GameTracker(store, lambda: {sid}), gamepad=pad)
    core.start()
    core._queue.put(("window", "race.exe", None, 1))
    core._queue.put(("games", [ProcessObservation(3, 0, sid)], True, 2, 2))
    core._queue.put(("idle", 5 * MIN))
    now = 6 * MIN
    pad.active = True
    core.checkpoint()
    pad.active = False
    now = 11 * MIN
    core.checkpoint()
    assert runs(store, "app_intervals") == [(1, 5*MIN), (6*MIN, 11*MIN)]
    assert runs(store) == [(2, None)]


def test_gamepad_dead_zone_buttons_and_triggers():
    from timetrace.backends.gamepad import PadState
    pad = PadState({0: (-32768, 32767, 0), 2: (0, 255, 0), 16: (-1, 1, 0)})
    assert not pad.feed(3, 0, 900)
    assert pad.feed(3, 0, 13000)
    assert not pad.feed(3, 0, 13100)
    assert pad.feed(3, 2, 60)
    assert pad.feed(3, 16, -1)
    assert not pad.feed(1, 30, 1)
    assert pad.feed(1, 304, 1)
