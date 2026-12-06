import sys
import os
import logging
from datetime import datetime, timezone
from typing import Optional

from . import __version__


def _make_single_instance_adaptor(on_raise):
    """QObject exposing Raise() as a Qt slot so a second TimeTrace process
    can ask this one to show its window. Same ExportAllSlots pattern as
    Task 12's `_TimeTraceDBusAdaptor`; verify the exact registerObject call
    against the installed PySide6 version when implementing."""
    from PySide6.QtCore import QObject, Slot

    class _SingleInstanceAdaptor(QObject):
        @Slot()
        def Raise(self) -> None:
            on_raise()

    return _SingleInstanceAdaptor()


def build_app(argv: list[str]):
    from PySide6.QtCore import QLockFile, Qt, QTimer
    is_macos = sys.platform == "darwin"
    is_windows = sys.platform == "win32"
    if not (is_macos or is_windows):
        from PySide6.QtDBus import QDBusConnection, QDBusInterface
    from PySide6.QtWidgets import QApplication, QSystemTrayIcon

    from timetrace import paths, theme
    from timetrace.backends.idle_factory import select_idle_backend
    from timetrace.backends.sleep_monitor import NullSleepMonitor, SleepMonitor
    from timetrace.backends.window_factory import select_window_backend
    from timetrace.config import load_config
    from timetrace.db import Store
    from timetrace.env_detect import detect_desktop_environment, detect_session_type
    from timetrace.icons import app_icon
    from timetrace.sync.app_icons import LocalIconCollector
    from timetrace.sync.network import DesktopSync
    from timetrace.sync.storage import SyncStore
    from timetrace.tracking.coordinator import TrackingCoordinator
    from timetrace.ui.main_window import MainWindow
    from timetrace.ui.settings_dialog import SettingsDialog
    from timetrace.ui.sync_dialog import SyncDialog
    from timetrace.ui.tray import TrayIcon

    logging.basicConfig(level=logging.DEBUG if os.getenv("TIMETRACE_DEBUG") == "1" else logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    app = QApplication.instance() or QApplication(argv)
    app.setQuitOnLastWindowClosed(False)
    if is_macos:
        app.setApplicationName("TimeTrace")
    else:
        app.setDesktopFileName("timetrace")
    app.setWindowIcon(app_icon())

    lock = None
    single_instance = None
    if is_macos:
        data_dir = paths.data_dir()
        data_dir.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(data_dir / "TimeTrace.lock"))
        lock.setStaleLockTime(0)
        is_primary_instance = lock.tryLock(0)
    elif is_windows:
        from timetrace.single_instance_windows import WindowsSingleInstance
        single_instance = WindowsSingleInstance()
        is_primary_instance = single_instance.acquire(lambda: None)
    else:
        bus = QDBusConnection.sessionBus()
        is_primary_instance = not bus.isConnected() or bus.registerService("org.timetrace.App")
    if not is_primary_instance:
        if not (is_windows or is_macos):
            iface = QDBusInterface("org.timetrace.App", "/App", "", bus)
            iface.call("Raise")
        return app, None, None, None, None

    config = load_config(paths.config_file_path())

    theme_watch_unsubscribe: list = [None]

    def set_theme(mode: str) -> None:
        if theme_watch_unsubscribe[0] is not None:
            theme_watch_unsubscribe[0]()
            theme_watch_unsubscribe[0] = None
        theme.apply_theme(app, mode)
        if mode == "system":
            theme_watch_unsubscribe[0] = theme.watch_system_color_scheme(
                lambda scheme: theme.apply_theme(app, "system")
            )

    set_theme(config.theme)

    store = Store(paths.db_file_path())
    tz = datetime.now().astimezone().tzinfo or timezone.utc

    desktop = detect_desktop_environment()
    session = detect_session_type()
    idle_backend = select_idle_backend(desktop, session)
    window_backend = select_window_backend(desktop, session)
    fullscreen_playback = None
    if is_macos:
        from timetrace.backends.macos import is_playing_fullscreen
        fullscreen_playback = is_playing_fullscreen
    elif is_windows:
        from timetrace.backends.playback_windows import WindowsFullscreenPlayback
        fullscreen_playback = WindowsFullscreenPlayback()
    elif sys.platform.startswith("linux"):
        from timetrace.backends.playback_linux import is_playing_fullscreen
        fullscreen_playback = is_playing_fullscreen
    try:
        if is_macos:
            from timetrace.backends.macos import MacOSSleepMonitor
            sleep_backend = MacOSSleepMonitor()
        elif is_windows:
            from timetrace.backends.sleep_windows import WindowsSleepMonitor
            sleep_backend = WindowsSleepMonitor()
        else:
            sleep_backend = SleepMonitor()
    except Exception:
        sleep_backend = NullSleepMonitor()

    coordinator = TrackingCoordinator(
        store,
        idle_backend,
        window_backend,
        idle_threshold_ms=config.idle_threshold_minutes * 60_000,
        sleep_backend=sleep_backend,
        fullscreen_playback=fullscreen_playback,
    )
    coordinator.start()

    sync_store = SyncStore(paths.db_file_path())
    sync = DesktopSync(sync_store)
    window = MainWindow(store, tz=tz, sync_store=sync_store)

    def open_sync():
        dialog = SyncDialog(sync, parent=window)
        dialog.exec()
        window.refresh()

    window.syncRequested.connect(open_sync)
    window.setWindowTitle("TimeTrace")
    def update_extension_notice():
        extension_notice = " ".join(notice for backend in (window_backend, idle_backend)
                                    if (notice := getattr(backend, "extension_notice", None)))
        if window.statusBar().currentMessage() != extension_notice:
            window.statusBar().showMessage(extension_notice)

    update_extension_notice()

    def open_settings() -> None:
        nonlocal config
        dialog = SettingsDialog(
            config,
            config_path=paths.config_file_path(),
            on_idle_threshold_changed=coordinator.update_idle_threshold,
            on_theme_changed=set_theme,
            exec_path=sys.executable if is_windows or is_macos else "timetrace",
        )
        dialog.exec()
        config = load_config(paths.config_file_path())

    window.settingsRequested.connect(open_settings)

    if is_windows:
        def raise_window():
            window.show()
            window.raise_()
            window.activateWindow()
        single_instance.acquire(raise_window)
        window._single_instance = single_instance
    elif is_macos:
        def reopen_window(state) -> None:
            if state == Qt.ApplicationState.ApplicationActive and not window.isVisible():
                window.show()
                window.raise_()

        app.applicationStateChanged.connect(reopen_window)
    else:
        raise_adaptor = _make_single_instance_adaptor(
            lambda: (window.show(), window.raise_(), window.activateWindow())
        )
        bus.registerObject("/App", raise_adaptor, QDBusConnection.RegisterOption.ExportAllSlots)
        window._raise_adaptor = raise_adaptor  # keep the QObject alive

    closed = False

    def cleanup() -> None:
        nonlocal closed
        if closed:
            return
        closed = True
        event_timer.stop()
        refresh_timer.stop()
        checkpoint_timer.stop()
        coordinator.stop()
        sync.close()
        store.close()
        if single_instance is not None:
            single_instance.release()
        if lock is not None:
            app.applicationStateChanged.disconnect(reopen_window)
            lock.unlock()

    def quit_app() -> None:
        cleanup()
        app.quit()

    app.aboutToQuit.connect(cleanup)

    # Stock GNOME Shell runs no org.freedesktop.StatusNotifierWatcher (tray
    # support there is an opt-in extension), so QSystemTrayIcon there just
    # spams stderr with D-Bus "ServiceUnknown"/"not activatable" errors for
    # an icon that will never appear. isSystemTrayAvailable() reflects that
    # ahead of time; skip the tray rather than create a doomed one.
    tray = None
    if QSystemTrayIcon.isSystemTrayAvailable():
        tray = TrayIcon(window, on_quit=quit_app)
        tray.show()

    event_timer = QTimer()
    event_timer.timeout.connect(coordinator.process_pending_events)
    event_timer.timeout.connect(update_extension_notice)
    event_timer.start(250)

    refresh_timer = QTimer()
    refresh_timer.timeout.connect(window.refresh)
    icon_collector = LocalIconCollector(sync_store)
    refresh_timer.timeout.connect(lambda: icon_collector.refresh())
    refresh_timer.start(5000)

    checkpoint_timer = QTimer()
    checkpoint_timer.timeout.connect(coordinator.checkpoint)
    checkpoint_timer.start(1000)
    window._checkpoint_timer = checkpoint_timer

    window._event_timer = event_timer  # keep references alive
    window._refresh_timer = refresh_timer

    return app, window, coordinator, tray, quit_app


def main(argv: Optional[list[str]] = None) -> int:
    import signal

    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--version"]:
        print(f"timetrace {__version__}")
        return 0
    from timetrace.package_restart import maintenance_main
    maintenance_result = maintenance_main(argv)
    if maintenance_result is not None:
        return maintenance_result
    start_minimized = "--minimized" in argv
    argv = [a for a in argv if a != "--minimized"]

    app, window, coordinator, tray, quit_app = build_app(sys.argv[:1] + argv)
    if window is None:
        return 0  # another instance is already running and was asked to raise its window

    # SIGTERM/SIGINT are the standard way to stop a background GUI app without
    # UI access (logout, systemd stop, `kill`, Ctrl+C) -- without a handler,
    # Python's default action just terminates the process, skipping quit_app's
    # cleanup (coordinator.stop() -> backend teardown, e.g. the KWin script
    # backend unloading its script; store.close()). Calling straight into
    # quit_app() here is the standard pragmatic PySide6/Qt pattern for a
    # quit-once-on-shutdown path; Python only runs the handler once control
    # returns to the interpreter, which happens on every 250ms event_timer
    # tick, so delivery latency is bounded by that.
    signal.signal(signal.SIGTERM, lambda *_: quit_app())
    signal.signal(signal.SIGINT, lambda *_: quit_app())

    if not start_minimized:
        window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
