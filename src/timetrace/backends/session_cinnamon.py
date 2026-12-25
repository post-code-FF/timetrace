"""Read-only snapshots using Cinnamon's built-in org.Cinnamon.Eval method.

No extension, schema changes or injected persistent handlers are needed.
"""
import json
import time

# Only constant read-only code is sent to Eval, never titles or user input.
SNAPSHOT_SCRIPT = """(() => {
    const Meta = imports.gi.Meta;
    const Cinnamon = imports.gi.Cinnamon;
    const Main = imports.ui.main;
    const w = global.display.get_focus_window();
    const app = w ? Cinnamon.WindowTracker.get_default().get_window_app(w) : null;
    const locked = Main.screensaverController
        ? Main.screensaverController.locked
        : global.settings.get_boolean('session-locked-state');
    return {app_id: w ? ((app && app.get_id()) || w.get_wm_class() || '') : '',
            pid: w && w.get_pid ? w.get_pid() : 0,
            title: w ? (w.get_title() || '') : '',
            fullscreen: !!(w && w.is_fullscreen()),
            idle_ms: Meta.IdleMonitor.get_core().get_idletime(), locked: !!locked};
})()"""


class CinnamonSessionBackend:
    def __init__(self):
        from .session_bus import SnapshotLoop, DBusAddress, new_method_call
        address = DBusAddress("/org/Cinnamon", bus_name="org.Cinnamon", interface="org.Cinnamon")
        self._loop = SnapshotLoop(lambda: new_method_call(address, "Eval", "s", (SNAPSHOT_SCRIPT,)),
                                  self._reply, .5)
        self._stopped = True
        self._window = self._presence = self._fullscreen = None
        self._threshold = 300_000
        self.extension_notice = None

    def start_presence_monitor(self, threshold_ms, callback):
        self._threshold = threshold_ms
        self._presence = callback

    def start_fullscreen_monitor(self, callback):
        self._fullscreen = callback

    def update_threshold(self, threshold_ms):
        self._threshold = threshold_ms

    def start(self, on_window_changed):
        self._window = on_window_changed
        self._stopped = False
        self._loop.start()

    def _reply(self, args):
        try:
            if self._stopped:
                return
            if len(args) != 2 or args[0] is not True:
                raise ValueError("Cinnamon snapshot unavailable")
            self._accept(json.loads(args[1]))
            self.extension_notice = None
        except Exception:
            self._unavailable()

    def _accept(self, snapshot):
        if (not isinstance(snapshot, dict)
                or type(snapshot.get("idle_ms")) is not int or snapshot["idle_ms"] < 0
                or type(snapshot.get("locked")) is not bool
                or type(snapshot.get("fullscreen")) is not bool
                or not isinstance(snapshot.get("app_id"), str)
                or not isinstance(snapshot.get("title"), str)):
            raise ValueError("Invalid Cinnamon snapshot")
        ts = int(time.time() * 1000)
        blocked = snapshot["locked"]
        idle = not blocked and snapshot["idle_ms"] >= self._threshold
        if self._window:
            from .game_processes import focused_game
            resource = "" if blocked else focused_game(snapshot["app_id"], snapshot.get("pid"))
            self._window(resource, (snapshot["title"] or None) if not blocked else None, ts)
        if self._fullscreen:
            self._fullscreen(not blocked and snapshot["fullscreen"], ts)
        if self._presence:
            self._presence(idle, blocked, ts)

    def _unavailable(self):
        self.extension_notice = "Cinnamon не предоставляет данные об окне или простое; учёт приостановлен."
        ts = int(time.time() * 1000)
        if self._window:
            self._window("", None, ts)
        if self._presence:
            self._presence(False, True, ts)

    def stop(self):
        self._stopped = True
        self._loop.stop()
        self._window = self._presence = self._fullscreen = None
