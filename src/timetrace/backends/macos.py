"""Native macOS tracking through AppKit and Quartz."""
import time

from AppKit import (
    NSWorkspace,
    NSWorkspaceDidWakeNotification,
    NSWorkspaceWillSleepNotification,
)
from Foundation import NSOperationQueue
from PySide6.QtCore import QTimer
from Quartz import (
    CGDisplayBounds,
    CGGetActiveDisplayList,
    CGRectContainsRect,
    CGRectMakeWithDictionaryRepresentation,
    CGWindowListCopyWindowInfo,
    CGEventSourceSecondsSinceLastEventType,
    kCGAnyInputEventType,
    kCGEventSourceStateCombinedSessionState,
    kCGNullWindowID,
    kCGWindowBounds,
    kCGWindowLayer,
    kCGWindowListExcludeDesktopElements,
    kCGWindowListOptionOnScreenOnly,
    kCGWindowOwnerPID,
)

from timetrace.backends.idle_state_machine import IdleStateMachine


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _frontmost_app() -> tuple[str, str, int] | None:
    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    if app is None or app.bundleIdentifier() == "com.apple.loginwindow":
        return None
    url = app.bundleURL()
    identifier = app.bundleIdentifier() or (url.path() if url else None)
    if identifier:
        return str(identifier), str(app.localizedName() or identifier), app.processIdentifier()
    return None


def _frontmost_window_is_fullscreen(pid: int) -> bool:
    windows = CGWindowListCopyWindowInfo(
        kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements,
        kCGNullWindowID,
    )
    for window in windows or ():
        if window.get(kCGWindowOwnerPID) != pid or window.get(kCGWindowLayer) != 0:
            continue
        valid, bounds = CGRectMakeWithDictionaryRepresentation(window[kCGWindowBounds], None)
        error, displays, _ = CGGetActiveDisplayList(32, None, None)
        return valid and error == 0 and any(
            CGRectContainsRect(bounds, CGDisplayBounds(display)) for display in displays
        )
    return False


def _input_idle_ms() -> int:
    return int(1000 * CGEventSourceSecondsSinceLastEventType(
        kCGEventSourceStateCombinedSessionState, kCGAnyInputEventType,
    ))


class MacOSActiveAppBackend:
    def __init__(self, read_app=_frontmost_app, is_fullscreen=_frontmost_window_is_fullscreen) -> None:
        self._read_app = read_app
        self._is_fullscreen = is_fullscreen
        self._on_fullscreen = None
        self._fullscreen = False
        self._timer = QTimer()
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._poll)
        self._previous = None

    def start_fullscreen_monitor(self, callback) -> None:
        self._on_fullscreen = callback

    def start(self, on_window_changed) -> None:
        self._on_window_changed = on_window_changed
        self._previous = None
        self._poll()
        self._timer.start()

    def _poll(self) -> None:
        current = self._read_app()
        now = _now_ms()
        if current != self._previous:
            self._previous = current
            if current is None:
                self._on_window_changed("", None, now)
            else:
                identifier, name, _ = current
                self._on_window_changed(f"macos:{identifier}", name, now)
        if self._on_fullscreen is not None:
            fullscreen = current is not None and self._is_fullscreen(current[2])
            if fullscreen != self._fullscreen:
                self._fullscreen = fullscreen
                self._on_fullscreen(fullscreen, now)

    def stop(self) -> None:
        self._timer.stop()


class MacOSIdleBackend:
    def __init__(self, read_idle_ms=_input_idle_ms) -> None:
        self._read_idle_ms = read_idle_ms
        self._timer = QTimer()
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._poll)

    def start(self, threshold_ms, on_idle, on_resume) -> None:
        self._on_idle = on_idle
        self._on_resume = on_resume
        self._state = IdleStateMachine(threshold_ms)
        self._poll()
        self._timer.start()

    def update_threshold(self, threshold_ms) -> None:
        self._state.update_threshold(threshold_ms)
        self._poll()

    def _poll(self) -> None:
        now = _now_ms()
        transition = self._state.feed(self._read_idle_ms(), now)
        if transition == "idled":
            self._on_idle(now)
        elif transition == "resumed":
            self._on_resume(now)

    def stop(self) -> None:
        self._timer.stop()


class MacOSSleepMonitor:
    def __init__(self, center=None) -> None:
        self._center = center if center is not None else NSWorkspace.sharedWorkspace().notificationCenter()
        self._observers = []

    def start(self, on_sleep, on_wake) -> None:
        queue = NSOperationQueue.mainQueue()
        for name, callback in (
            (NSWorkspaceWillSleepNotification, on_sleep),
            (NSWorkspaceDidWakeNotification, on_wake),
        ):
            observer = self._center.addObserverForName_object_queue_usingBlock_(
                name, None, queue, lambda _, callback=callback: callback(_now_ms()),
            )
            self._observers.append(observer)

    def stop(self) -> None:
        for observer in self._observers:
            self._center.removeObserver_(observer)
        self._observers.clear()
