import plistlib
import sys

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS integration", allow_module_level=True)

from Foundation import NSNotificationCenter
from PySide6.QtCore import Qt

from timetrace import autostart
from timetrace.app_names import display_name
from timetrace.backends.macos import MacOSActiveAppBackend, MacOSIdleBackend, MacOSSleepMonitor
from timetrace.backends.idle_factory import select_idle_backend
from timetrace.backends.window_factory import select_window_backend


def test_fullscreen_display_assertion_must_be_for_video_playback(monkeypatch):
    import os
    from Foundation import NSActivityIdleDisplaySleepDisabled, NSProcessInfo
    from timetrace.backends import macos

    monkeypatch.setattr(macos, "_frontmost_app", lambda: ("test.app", "Test", os.getpid()))
    process = NSProcessInfo.processInfo()
    for label, expected in (("Keep display awake", False), ("Video Wake Lock", True)):
        activity = process.beginActivityWithOptions_reason_(NSActivityIdleDisplaySleepDisabled, label)
        try:
            assert macos.is_playing_fullscreen("macos:test.app", True) is expected
            assert not macos.is_playing_fullscreen("macos:test.app", False)
            assert not macos.is_playing_fullscreen("macos:other.app", True)
        finally:
            process.endActivity_(activity)
    assert not macos.is_playing_fullscreen("macos:test.app", True)


def test_macos_factories_select_native_backends(qapp):
    assert isinstance(select_idle_backend("other", "unknown"), MacOSIdleBackend)
    assert isinstance(select_window_backend("other", "unknown"), MacOSActiveAppBackend)


def test_active_app_reports_switches_and_display_name(qapp):
    current = [("com.apple.finder", "Finder", 101)]
    backend = MacOSActiveAppBackend(lambda: current[0])
    events = []
    backend.start(lambda app, title, ts: events.append((app, title)))
    try:
        backend._poll()
        current[0] = ("com.apple.TextEdit", "TextEdit", 102)
        backend._poll()
        current[0] = None
        backend._poll()
    finally:
        backend.stop()
    assert events == [("macos:com.apple.finder", "Finder"),
                      ("macos:com.apple.TextEdit", "TextEdit"), ("", None)]
    assert display_name(*events[1]) == "TextEdit"


def test_fullscreen_changes_are_reported_for_the_same_app(qapp):
    fullscreen = [False]
    events = []
    backend = MacOSActiveAppBackend(
        lambda: ("com.apple.finder", "Finder", 101), lambda pid: fullscreen[0],
    )
    backend.start_fullscreen_monitor(lambda value, ts: events.append(value))
    backend.start(lambda *_: None)
    try:
        fullscreen[0] = True
        backend._poll()
        backend._poll()
        fullscreen[0] = False
        backend._poll()
        assert events == [True, False]
    finally:
        backend.stop()



def test_fullscreen_video_window_can_be_behind_a_small_browser_window(monkeypatch):
    from Quartz import CGRectMake
    from timetrace.backends import macos

    def window(width, height, layer=0):
        return {macos.kCGWindowOwnerPID: 101, macos.kCGWindowLayer: layer,
                macos.kCGWindowBounds: {"X": 0, "Y": 0, "Width": width, "Height": height}}

    windows = [window(400, 300), window(1440, 900, 3)]
    monkeypatch.setattr(macos, "CGWindowListCopyWindowInfo", lambda *_: windows)
    monkeypatch.setattr(macos, "CGGetActiveDisplayList", lambda *_: (0, [1], 1))
    monkeypatch.setattr(macos, "CGDisplayBounds", lambda _: CGRectMake(0, 0, 1440, 900))
    assert macos._frontmost_window_is_fullscreen(101)
    windows.pop()
    assert not macos._frontmost_window_is_fullscreen(101)

def test_idle_callbacks_follow_threshold_and_resume(qapp):
    elapsed = [0]
    backend = MacOSIdleBackend(lambda: elapsed[0])
    events = []
    backend.start(60_000, lambda ts: events.append("idle"), lambda ts: events.append("resume"))
    try:
        elapsed[0] = 65_000
        backend._poll()
        backend._poll()
        backend.update_threshold(70_000)
        assert events == ["idle", "resume"]
    finally:
        backend.stop()


def test_sleep_monitor_observes_and_unsubscribes():
    from AppKit import NSWorkspaceDidWakeNotification, NSWorkspaceWillSleepNotification

    center = NSNotificationCenter.alloc().init()
    monitor = MacOSSleepMonitor(center)
    events = []
    monitor.start(lambda ts: events.append("sleep"), lambda ts: events.append("wake"))
    center.postNotificationName_object_(NSWorkspaceWillSleepNotification, None)
    center.postNotificationName_object_(NSWorkspaceDidWakeNotification, None)
    monitor.stop()
    center.postNotificationName_object_(NSWorkspaceWillSleepNotification, None)
    assert events == ["sleep", "wake"]


def test_launch_agent_preserves_bundle_path_with_spaces(tmp_path, monkeypatch):
    agent = tmp_path / "org.timetrace.app.plist"
    monkeypatch.setattr(autostart, "_macos_launch_agent", lambda: agent)
    executable = tmp_path / "TimeTrace Test.app/Contents/MacOS/TimeTrace"
    autostart.set_autostart_enabled(True, exec_path=str(executable))
    plist = plistlib.loads(agent.read_bytes())
    assert plist["ProgramArguments"] == [
        "/usr/bin/open", "-g", "-a", str(executable.parents[2]), "--args", "--minimized",
    ]
    assert plist["RunAtLoad"] is True
    assert autostart.is_autostart_enabled()
    autostart.set_autostart_enabled(False)
    assert not autostart.is_autostart_enabled()


def test_build_app_starts_tracking_and_rejects_duplicate(qapp):
    from timetrace.__main__ import build_app

    app, window, coordinator, tray, quit_app = build_app([])
    try:
        assert window.windowTitle() == "TimeTrace"
        assert isinstance(coordinator._window_backend, MacOSActiveAppBackend)
        assert isinstance(coordinator._idle_backend, MacOSIdleBackend)
        assert isinstance(coordinator._sleep_backend, MacOSSleepMonitor)
        assert build_app([])[1] is None
        assert not window.isVisible()
        app.applicationStateChanged.emit(Qt.ApplicationState.ApplicationActive)
        assert window.isVisible()
    finally:
        quit_app()


def test_native_icons_from_catalog_workers(tmp_path):
    import base64
    from concurrent.futures import ThreadPoolExecutor
    from io import BytesIO

    from PIL import Image
    from timetrace.icons import icon_png
    from timetrace.service import Core
    from timetrace.statistics.intervals import identify

    resources = ["macos:com.apple.finder", "macos:com.apple.TextEdit"]
    with Core(tmp_path/"data.db", headless=True) as core, ThreadPoolExecutor(2) as pool:
        for i, resource in enumerate(resources):
            core.store.open_app_interval(resource, None, i*10)
            core.store.close_open_app_interval(i*10+10)

        def load(resource):
            sid = identify(core.store.device, resource)
            reply = core.dispatch(dict(v=1, id=1, method="catalog", params={"icon": sid}))
            url = reply["result"]["dataUrl"]
            assert url and url.startswith("data:image/png;base64,")
            png = base64.b64decode(url.split(",")[1])
            with Image.open(BytesIO(png)) as image:
                assert image.size == (128, 128) and image.getbbox()
            return png

        first, second = pool.map(load, resources)
        assert first != second
        pool.submit(core.collect_icons).result()
        assert len(core.replica.icons(core.store.device)) == 2
    assert not icon_png("macos:invalid.nonexistent.app")
    assert not icon_png("macos:/etc/passwd")
    assert not icon_png(resources[0], 129)


def test_service_processes_cocoa_notifications(tmp_path, monkeypatch):
    import io
    import threading
    from Foundation import NSOperationQueue
    from timetrace import service

    delivered = threading.Event()

    class Reader:
        def readline(self, limit):
            NSOperationQueue.mainQueue().addOperationWithBlock_(delivered.set)
            delivered.wait(timeout=1)
            return ""

    monkeypatch.setattr(service, "desktop_backends", lambda: dict(
        idle_backend=service.NullIdleBackend(), window_backend=service.NullActiveWindowBackend()))
    assert service.run_service(Reader(), io.StringIO(), path=tmp_path/"events.db") == 0
    assert delivered.is_set()


def test_macos_catalog_does_not_scan_desktop_for_linux_launchers(monkeypatch):
    from timetrace import app_names

    scanned = []
    monkeypatch.setattr(app_names, "entries", lambda paths: scanned.extend(paths) or [])
    resolver = app_names.AppNameResolver(steam_roots=[])
    assert resolver.display_name("macos:com.apple.finder")
    assert not scanned
