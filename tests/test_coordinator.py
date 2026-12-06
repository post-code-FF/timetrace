# tests/test_coordinator.py
from timetrace.backends.idle_base import NullIdleBackend
from timetrace.backends.window_base import NullActiveWindowBackend
from timetrace.db import Store
from timetrace.tracking.coordinator import TrackingCoordinator


class FakeIdleBackend:
    def __init__(self):
        self.on_idle = None
        self.on_resume = None
        self.started_threshold_ms = None
        self.updated_threshold_ms = None
        self.stopped = False

    def start(self, threshold_ms, on_idle, on_resume):
        self.started_threshold_ms = threshold_ms
        self.on_idle = on_idle
        self.on_resume = on_resume

    def update_threshold(self, threshold_ms):
        self.updated_threshold_ms = threshold_ms

    def stop(self):
        self.stopped = True


class FakeWindowBackend:
    def __init__(self):
        self.on_window_changed = None
        self.stopped = False

    def start(self, on_window_changed):
        self.on_window_changed = on_window_changed

    def stop(self):
        self.stopped = True


def make_coordinator(tmp_path, clock_values):
    store = Store(tmp_path / "data.db")
    idle = FakeIdleBackend()
    window = FakeWindowBackend()
    clock = iter(clock_values)
    coordinator = TrackingCoordinator(
        store, idle, window, idle_threshold_ms=5000, clock=lambda: next(clock)
    )
    return store, idle, window, coordinator


class FakeSleepBackend:
    def __init__(self):
        self.on_sleep = None
        self.on_wake = None
        self.stopped = False

    def start(self, on_sleep, on_wake):
        self.on_sleep = on_sleep
        self.on_wake = on_wake

    def stop(self):
        self.stopped = True


def make_coordinator_with_sleep(tmp_path, clock_values):
    store = Store(tmp_path / "data.db")
    idle = FakeIdleBackend()
    window = FakeWindowBackend()
    sleep = FakeSleepBackend()
    clock = iter(clock_values)
    coordinator = TrackingCoordinator(
        store, idle, window, idle_threshold_ms=5000, clock=lambda: next(clock), sleep_backend=sleep
    )
    return store, idle, window, sleep, coordinator


class RaisingIdleBackend:
    def start(self, threshold_ms, on_idle, on_resume):
        raise RuntimeError("idle backend unavailable on this environment")


class RaisingWindowBackend:
    def start(self, on_window_changed):
        raise RuntimeError("window backend unavailable on this environment")


class RaisingSleepBackend:
    def start(self, on_sleep, on_wake):
        raise RuntimeError("sleep monitor unavailable on this environment")


def test_start_survives_idle_backend_start_failure(tmp_path, capsys):
    store = Store(tmp_path / "data.db")
    window = FakeWindowBackend()
    coordinator = TrackingCoordinator(
        store, RaisingIdleBackend(), window, idle_threshold_ms=5000, clock=lambda: 1000
    )

    coordinator.start()  # must not raise

    assert isinstance(coordinator._idle_backend, NullIdleBackend)
    assert window.on_window_changed is not None  # window backend still armed
    assert store.get_open_presence_interval() is not None
    assert "idle backend failed to start" in capsys.readouterr().err
    store.close()


def test_start_survives_window_backend_start_failure(tmp_path, capsys):
    store = Store(tmp_path / "data.db")
    idle = FakeIdleBackend()
    coordinator = TrackingCoordinator(
        store, idle, RaisingWindowBackend(), idle_threshold_ms=5000, clock=lambda: 1000
    )

    coordinator.start()  # must not raise

    assert isinstance(coordinator._window_backend, NullActiveWindowBackend)
    assert idle.started_threshold_ms == 5000  # idle backend still armed
    assert store.get_open_presence_interval() is not None
    assert "window backend failed to start" in capsys.readouterr().err
    store.close()


def test_start_survives_sleep_backend_start_failure(tmp_path, capsys):
    from timetrace.backends.sleep_monitor import NullSleepMonitor

    store = Store(tmp_path / "data.db")
    idle = FakeIdleBackend()
    window = FakeWindowBackend()
    coordinator = TrackingCoordinator(
        store,
        idle,
        window,
        idle_threshold_ms=5000,
        clock=lambda: 1000,
        sleep_backend=RaisingSleepBackend(),
    )

    coordinator.start()  # must not raise

    assert isinstance(coordinator._sleep_backend, NullSleepMonitor)
    assert idle.started_threshold_ms == 5000  # idle backend still armed
    assert window.on_window_changed is not None  # window backend still armed
    assert "sleep monitor failed to start" in capsys.readouterr().err
    store.close()


def test_start_opens_active_presence_interval_and_arms_backends(tmp_path):
    store, idle, window, coordinator = make_coordinator(tmp_path, [1000])
    coordinator.start()

    assert idle.started_threshold_ms == 5000
    assert window.on_window_changed is not None
    open_interval = store.get_open_presence_interval()
    assert open_interval is not None
    assert open_interval.state == "active"
    assert open_interval.start_ts == 1000
    store.close()


def test_window_change_while_active_opens_app_interval(tmp_path):
    store, idle, window, coordinator = make_coordinator(tmp_path, [1000, 2000])
    coordinator.start()
    window.on_window_changed("firefox", "Mozilla Firefox", 2000)
    coordinator.process_pending_events()

    open_app = store.get_open_app_interval()
    assert open_app is not None
    assert open_app.resource_class == "firefox"
    assert open_app.start_ts == 2000
    store.close()


def test_repeated_same_window_event_does_not_churn_db(tmp_path):
    store, idle, window, coordinator = make_coordinator(tmp_path, [1000, 2000, 3000])
    coordinator.start()
    window.on_window_changed("firefox", "Mozilla Firefox", 2000)
    coordinator.process_pending_events()
    first_open = store.get_open_app_interval()

    window.on_window_changed("firefox", "Mozilla Firefox — tab 2", 3000)
    coordinator.process_pending_events()
    second_open = store.get_open_app_interval()

    assert second_open.id == first_open.id  # same interval, not a new row
    assert second_open.start_ts == first_open.start_ts
    store.close()


def test_switching_window_closes_old_app_interval_and_opens_new_one(tmp_path):
    store, idle, window, coordinator = make_coordinator(tmp_path, [1000, 2000, 3000])
    coordinator.start()
    window.on_window_changed("firefox", "Mozilla Firefox", 2000)
    coordinator.process_pending_events()
    window.on_window_changed("code", "VS Code", 3000)
    coordinator.process_pending_events()

    open_app = store.get_open_app_interval()
    assert open_app.resource_class == "code"
    assert open_app.start_ts == 3000

    day_rows = store.app_intervals_for_day(0, 10_000, now_ts=3000)
    firefox_rows = [r for r in day_rows if r.resource_class == "firefox"]
    assert len(firefox_rows) == 1
    assert firefox_rows[0].end_ts == 3000
    store.close()


def test_idle_closes_presence_and_app_intervals(tmp_path):
    store, idle, window, coordinator = make_coordinator(tmp_path, [1000, 2000, 6000])
    coordinator.start()
    window.on_window_changed("firefox", "Mozilla Firefox", 2000)
    coordinator.process_pending_events()

    idle.on_idle(6000)
    coordinator.process_pending_events()

    assert store.get_open_app_interval() is None
    presence = store.get_open_presence_interval()
    assert presence.state == "idle"
    assert presence.start_ts == 6000
    store.close()


def test_sleep_closes_presence_and_app_intervals(tmp_path):
    store, idle, window, sleep, coordinator = make_coordinator_with_sleep(
        tmp_path, [1000, 2000, 6000]
    )
    coordinator.start()
    window.on_window_changed("firefox", "Mozilla Firefox", 2000)
    coordinator.process_pending_events()

    sleep.on_sleep(6000)
    coordinator.process_pending_events()

    assert store.get_open_app_interval() is None
    presence = store.get_open_presence_interval()
    assert presence.state == "sleep"
    assert presence.start_ts == 6000
    store.close()


def test_wake_reopens_active_presence_and_last_known_app(tmp_path):
    store, idle, window, sleep, coordinator = make_coordinator_with_sleep(
        tmp_path, [1000, 2000, 6000, 9000]
    )
    coordinator.start()
    window.on_window_changed("firefox", "Mozilla Firefox", 2000)
    coordinator.process_pending_events()
    sleep.on_sleep(6000)
    coordinator.process_pending_events()

    sleep.on_wake(9000)
    coordinator.process_pending_events()

    presence = store.get_open_presence_interval()
    assert presence.state == "active"
    assert presence.start_ts == 9000

    open_app = store.get_open_app_interval()
    assert open_app is not None
    assert open_app.resource_class == "firefox"
    assert open_app.start_ts == 9000
    store.close()


def test_sleep_while_already_idle_closes_idle_presence_interval(tmp_path):
    store, idle, window, sleep, coordinator = make_coordinator_with_sleep(
        tmp_path, [1000, 6000, 7000]
    )
    coordinator.start()
    idle.on_idle(6000)
    coordinator.process_pending_events()

    sleep.on_sleep(7000)
    coordinator.process_pending_events()

    presence = store.get_open_presence_interval()
    assert presence.state == "sleep"
    assert presence.start_ts == 7000
    store.close()


def test_resume_reopens_app_interval_for_last_known_window_without_new_event(tmp_path):
    store, idle, window, coordinator = make_coordinator(tmp_path, [1000, 2000, 6000, 9000])
    coordinator.start()
    window.on_window_changed("firefox", "Mozilla Firefox", 2000)
    coordinator.process_pending_events()
    idle.on_idle(6000)
    coordinator.process_pending_events()

    idle.on_resume(9000)
    coordinator.process_pending_events()

    presence = store.get_open_presence_interval()
    assert presence.state == "active"
    assert presence.start_ts == 9000

    open_app = store.get_open_app_interval()
    assert open_app is not None
    assert open_app.resource_class == "firefox"
    assert open_app.start_ts == 9000
    store.close()


def test_window_event_while_idle_is_remembered_but_not_written(tmp_path):
    store, idle, window, coordinator = make_coordinator(tmp_path, [1000, 6000, 7000, 9000])
    coordinator.start()
    idle.on_idle(6000)
    coordinator.process_pending_events()

    window.on_window_changed("code", "VS Code", 7000)  # focus-steal while idle
    coordinator.process_pending_events()
    assert store.get_open_app_interval() is None  # not written while idle

    idle.on_resume(9000)
    coordinator.process_pending_events()
    open_app = store.get_open_app_interval()
    assert open_app.resource_class == "code"  # remembered window is used on resume
    assert open_app.start_ts == 9000
    store.close()


def test_update_idle_threshold_forwards_minutes_as_ms(tmp_path):
    store, idle, window, coordinator = make_coordinator(tmp_path, [1000])
    coordinator.start()
    coordinator.update_idle_threshold(10)
    assert idle.updated_threshold_ms == 600_000
    store.close()


def test_stop_stops_backends_and_closes_open_intervals(tmp_path):
    store, idle, window, coordinator = make_coordinator(tmp_path, [1000, 2000, 5000])
    coordinator.start()
    window.on_window_changed("firefox", "Mozilla Firefox", 2000)
    coordinator.process_pending_events()

    coordinator.stop()

    assert idle.stopped is True
    assert window.stopped is True
    assert store.get_open_presence_interval() is None
    assert store.get_open_app_interval() is None
    store.close()


def test_stop_stops_sleep_backend(tmp_path):
    store, idle, window, sleep, coordinator = make_coordinator_with_sleep(tmp_path, [1000, 5000])
    coordinator.start()
    coordinator.stop()
    assert sleep.stopped is True
    store.close()


def test_start_reconciles_stale_open_intervals_from_previous_run(tmp_path):
    db_path = tmp_path / "data.db"
    stale_store = Store(db_path)
    stale_store.open_presence_interval("active", 500)
    stale_store.open_app_interval("old-app", None, 500)
    stale_store.close()

    store = Store(db_path)
    idle = FakeIdleBackend()
    window = FakeWindowBackend()
    coordinator = TrackingCoordinator(store, idle, window, idle_threshold_ms=5000, clock=lambda: 1000)
    coordinator.start()

    # the stale rows must be closed at startup time, and a fresh interval opened
    day_rows = store.presence_intervals_for_day(0, 10_000, now_ts=1000)
    closed_stale = [r for r in day_rows if r.start_ts == 500]
    assert len(closed_stale) == 1
    assert closed_stale[0].end_ts == 1000
    assert store.get_open_presence_interval().start_ts == 1000
    store.close()


def test_focus_loss_closes_interval_and_never_counts_empty_application(tmp_path):
    store, idle, window, c = make_coordinator(tmp_path, [1000, 5000])
    c.start()
    window.on_window_changed('firefox.desktop', None, 2000)
    window.on_window_changed('', None, 3000)
    c.process_pending_events()
    assert store.get_open_app_interval() is None
    rows = store.app_intervals_for_day(0, 10_000, 4000)
    assert [(r.resource_class, r.start_ts, r.end_ts) for r in rows] == [('firefox.desktop', 2000, 3000)]
    c.stop()
    store.close()


def test_duplicate_resume_does_not_create_overlapping_app_intervals(tmp_path):
    store, idle, window, c = make_coordinator(tmp_path, [1000, 5000])
    c.start()
    window.on_window_changed('firefox', None, 2000)
    idle.on_resume(2500)
    idle.on_resume(3000)
    c.process_pending_events()
    c.stop()
    rows = store.app_intervals_for_day(0, 10_000, 5000)
    assert [(r.start_ts, r.end_ts) for r in rows] == [(2000, 5000)]
    store.close()


def test_idle_resume_during_suspend_cannot_reopen_foreground(tmp_path):
    store, idle, window, sleep, c = make_coordinator_with_sleep(tmp_path, [1000, 10000])
    c.start()
    window.on_window_changed('editor', None, 2000)
    sleep.on_sleep(3000)
    idle.on_resume(4000)
    c.process_pending_events()
    assert store.get_open_app_interval() is None
    assert store.get_open_presence_interval().state == 'sleep'
    sleep.on_wake(8000)
    c.process_pending_events()
    assert store.get_open_app_interval().start_ts == 8000
    c.stop()
    store.close()


class FakeSessionBackend(FakeWindowBackend):
    def start_presence_monitor(self, threshold, callback):
        self.presence = callback


def test_gnome_lock_unlock_disconnect_and_reconnect_exact_totals(tmp_path):
    store = Store(tmp_path / 'data.db')
    window = FakeSessionBackend()
    c = TrackingCoordinator(store, NullIdleBackend(), window, 5000, clock=lambda: 16000)
    # Use a real start earlier than the synthetic transitions.
    c._clock = lambda: 1000
    c.start()
    # First snapshot and focus, lock, unlock, bridge outage, recover.
    for rc, blocked, ts in [('terminal.desktop', False, 2000), ('', True, 5000),
                            ('firefox.desktop', False, 8000), ('', True, 11000),
                            ('editor.desktop', False, 14000)]:
        window.on_window_changed(rc, None, ts)
        window.presence(False, blocked, ts)
    c.process_pending_events()
    c._clock = lambda: 16000
    c.stop()
    rows = store.app_intervals_for_day(0, 20000, 16000)
    assert [(r.resource_class, r.end_ts-r.start_ts) for r in rows] == [
        ('terminal.desktop', 3000), ('firefox.desktop', 3000), ('editor.desktop', 2000)]
    assert sum(r.end_ts-r.start_ts for r in rows) == 8000
    store.close()


def test_queued_focus_switch_is_flushed_before_stop(tmp_path):
    store, idle, window, c = make_coordinator(tmp_path, [1000, 4000])
    c.start()
    window.on_window_changed('terminal', None, 2000)
    window.on_window_changed('editor', None, 3000)
    c.stop()
    rows = store.app_intervals_for_day(0, 10000, 4000)
    assert [(r.resource_class, r.start_ts, r.end_ts) for r in rows] == [
        ('terminal', 2000, 3000), ('editor', 3000, 4000)]
    store.close()


class FakeFullscreenWindowBackend(FakeWindowBackend):
    def start_fullscreen_monitor(self, callback):
        self.fullscreen = callback


def test_fullscreen_exempts_idle_until_fullscreen_ends(tmp_path):
    store = Store(tmp_path / 'data.db')
    idle, window = FakeIdleBackend(), FakeFullscreenWindowBackend()
    c = TrackingCoordinator(
        store, idle, window, 5000, clock=lambda: 1000,
        fullscreen_playback=lambda app, fullscreen: app == 'firefox' and fullscreen,
    )
    c.start()
    window.on_window_changed('firefox', 'YouTube', 2000)
    window.fullscreen(True, 2000)
    idle.on_idle(7000)
    c.process_pending_events()
    assert store.get_open_presence_interval().state == 'active'
    assert store.get_open_app_interval().start_ts == 2000
    window.fullscreen(False, 9000)
    c.process_pending_events()
    assert store.get_open_presence_interval().state == 'idle'
    assert store.get_open_presence_interval().start_ts == 9000
    assert store.get_open_app_interval() is None
    idle.on_resume(10000)
    c.process_pending_events()
    assert store.get_open_presence_interval().state == 'active'
    assert store.get_open_app_interval().start_ts == 10000
    store.close()



def test_fullscreen_video_stays_active_past_idle_but_pause_and_windowed_playback_do_not(tmp_path):
    store = Store(tmp_path / 'data.db')
    idle, window = FakeIdleBackend(), FakeFullscreenWindowBackend()
    clock, playing = [1000], [True]
    c = TrackingCoordinator(
        store, idle, window, 300_000, clock=lambda: clock[0],
        fullscreen_playback=lambda app, fullscreen: app == 'firefox' and fullscreen and playing[0],
    )
    c.start()
    window.on_window_changed('firefox', 'VK Видео', 2000)
    window.fullscreen(True, 2000)
    idle.on_idle(302000)
    c.process_pending_events()
    assert store.get_open_presence_interval().state == 'active'
    assert store.get_open_app_interval().resource_class == 'firefox'

    playing[0] = False
    clock[0] = 303000
    c.process_pending_events()
    assert store.get_open_presence_interval().state == 'idle'
    assert store.get_open_presence_interval().start_ts == 303000

    playing[0] = True
    clock[0] = 304000
    c.process_pending_events()
    assert store.get_open_presence_interval().state == 'active'

    window.fullscreen(False, 305000)
    c.process_pending_events()
    assert store.get_open_presence_interval().state == 'idle'

    window.on_window_changed('game', 'Fullscreen game', 306000)
    window.fullscreen(True, 306000)
    c.process_pending_events()
    assert store.get_open_presence_interval().start_ts == 305000
    store.close()

def test_fullscreen_cannot_override_sleep_or_blocked_session(tmp_path):
    store = Store(tmp_path / 'data.db')
    idle, window, sleep = FakeIdleBackend(), FakeFullscreenWindowBackend(), FakeSleepBackend()
    c = TrackingCoordinator(
        store, idle, window, 5000, clock=lambda: 1000, sleep_backend=sleep,
        fullscreen_playback=lambda app, fullscreen: app == 'firefox' and fullscreen,
    )
    c.start()
    window.on_window_changed('firefox', 'Video', 2000)
    window.fullscreen(True, 2000)
    idle.on_idle(7000)
    sleep.on_sleep(8000)
    c.process_pending_events()
    assert store.get_open_presence_interval().state == 'sleep'
    sleep.on_wake(9000)
    c._queue.put(('session', True, True, 9000))
    c.process_pending_events()
    assert store.get_open_presence_interval().state == 'idle'
    store.close()


def test_background_window_and_title_changes_do_not_end_idle(tmp_path):
    store, idle, window, c = make_coordinator(tmp_path, [1000])
    c.start()
    idle.on_idle(6000)
    for ts in (7000, 8000, 9000):
        window.on_window_changed('plasmashell', f'Wallpaper or notification {ts}', ts)
    c.process_pending_events()
    assert store.get_open_presence_interval().state == 'idle'
    assert store.get_open_presence_interval().start_ts == 6000
    assert store.get_open_app_interval() is None
    store.close()


def test_input_during_fullscreen_clears_idle_before_leaving_fullscreen(tmp_path):
    store = Store(tmp_path / 'data.db')
    idle, window = FakeIdleBackend(), FakeFullscreenWindowBackend()
    c = TrackingCoordinator(
        store, idle, window, 5000, clock=lambda: 1000,
        fullscreen_playback=lambda app, fullscreen: app == 'firefox' and fullscreen,
    )
    c.start()
    window.on_window_changed('firefox', 'Video', 2000)
    idle.on_idle(6000)
    c.process_pending_events()
    assert store.get_open_presence_interval().state == 'idle'
    window.fullscreen(True, 7000)
    c.process_pending_events()
    assert store.get_open_presence_interval().state == 'active'
    idle.on_resume(8000)
    window.fullscreen(False, 9000)
    c.process_pending_events()
    assert store.get_open_presence_interval().state == 'active'
    assert store.get_open_presence_interval().start_ts == 7000
    idle.on_idle(13000)
    c.process_pending_events()
    assert store.get_open_presence_interval().state == 'idle'
    assert store.get_open_presence_interval().start_ts == 13000
    store.close()
