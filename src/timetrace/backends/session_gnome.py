"""Versioned, read-only GNOME Shell bridge; persistent D-Bus connection.

The bundled extension is installed and enabled when tracking starts in GNOME 51.
Snapshot replay covers notification loss; an unavailable bridge fails closed
rather than charging stale foreground.
"""
import json
import logging
import time
from collections.abc import Callable

from timetrace.backends.gnome_extension import install_and_enable

log = logging.getLogger(__name__)
SERVICE = "org.gnome.Shell"
PATH = "/org/timetrace/Bridge"
INTERFACE = "org.timetrace.Bridge1"


class EventStream:
    """Validate and deduplicate the versioned stream independently of Qt."""
    def __init__(self):
        self.epoch = ""
        self.seq = 0
        self.last_ts = 0

    @property
    def cursor(self):
        return f"{self.epoch}:{self.seq}"

    def decode(self, payload: str):
        if len(payload) > 4_000_000:
            raise ValueError("oversized bridge response")
        packet = json.loads(payload)
        events = packet["events"]
        if not isinstance(events, list) or len(events) > 600:
            raise ValueError("invalid event batch")
        if packet.get("overflow"):
            log.warning("GNOME history overflow: unobserved intervals will remain untracked")
            events = events[-1:]
        for e in events:
            if (e.get("version") != 1 or not isinstance(e.get("epoch"), str)
                    or type(e.get("seq")) is not int or type(e.get("ts")) is not int
                    or type(e.get("idle_ms")) is not int
                    or type(e.get("locked")) is not bool or type(e.get("available")) is not bool
                    or not isinstance(e.get("app_id"), str)
                    or type(e.get("fullscreen", False)) is not bool
                    or not isinstance(e.get("title"), str)):
                raise ValueError("invalid GNOME event")
            if e["epoch"] == self.epoch and e["seq"] <= self.seq:
                continue
            if e["seq"] < 1 or e["ts"] < 0:
                raise ValueError("invalid event sequence/timestamp")
            gap = bool(self.epoch) and (packet.get("overflow") or e["epoch"] != self.epoch)
            previous_ts = self.last_ts
            self.epoch, self.seq = e["epoch"], e["seq"]
            self.last_ts = max(self.last_ts, e["ts"])
            yield dict(e, ts=self.last_ts, gap_since=previous_ts if gap else None)


class GnomeSessionBackend:
    def __init__(self):
        from .session_bus import SnapshotLoop, MatchRule, DBusAddress, new_method_call
        address = DBusAddress(PATH, bus_name=SERVICE, interface=INTERFACE)
        self._loop = SnapshotLoop(
            lambda: new_method_call(address, "GetEvents", "s", (self._stream.cursor,)),
            self._reply, 1, MatchRule(type="signal", interface=INTERFACE, path=PATH, member="Changed"))
        self._stream = EventStream()
        self._last_seen = time.monotonic()
        self._window = None
        self._fullscreen = None
        self._presence = None
        self._threshold = 300_000
        self._stopped = True
        self._unavailable = False
        self._last_state = None
        self._fullscreen_supported = False
        self.extension_notice = None

    def start_presence_monitor(self, threshold_ms: int, callback: Callable):
        self._threshold = threshold_ms
        self._presence = callback

    def start_fullscreen_monitor(self, callback: Callable):
        self._fullscreen = callback

    def update_threshold(self, threshold_ms: int):
        self._threshold = threshold_ms
        self._last_state = None
        self._poll()

    def start(self, on_window_changed):
        self.extension_notice = install_and_enable()
        if self.extension_notice:
            log.warning(self.extension_notice)
        self._window = on_window_changed
        self._stopped = False
        self._loop.start()

    def _poll(self):
        self._loop.pending.set()

    def _reply(self, args):
        try:
            if self._stopped:
                return
            if len(args) != 1:
                raise RuntimeError("GNOME bridge unavailable")
            for e in self._stream.decode(args[0]):
                self._accept(e)
                self._last_seen = time.monotonic()
            if time.monotonic() - self._last_seen > 3:
                raise RuntimeError("GNOME heartbeat expired")
            self._unavailable = False
            self.extension_notice = None if self._fullscreen_supported else (
                "Для учёта полноэкранных приложений выйдите из сеанса GNOME и войдите снова: "
                "в памяти ещё работает предыдущее расширение TimeTrace."
            )
        except Exception as exc:
            if self.extension_notice is None:
                self.extension_notice = (
                    "Расширение TimeTrace недоступно. Выйдите из сеанса GNOME и войдите снова; "
                    "если это не поможет, проверьте расширения в настройках GNOME."
                )
            if not self._unavailable:
                log.warning("GNOME bridge unavailable: %s; foreground paused", exc)
                self._unavailable = True
                ts = self._stream.last_ts or int(time.time() * 1000)
                self._stream.last_ts = ts
                self._last_state = None
                if self._presence:
                    self._presence(False, True, ts)
                if self._window:
                    self._window("", None, ts)

    def _accept(self, e):
        self._fullscreen_supported = "fullscreen" in e
        if e.get("gap_since") is not None:
            if self._presence:
                self._presence(False, True, e["gap_since"])
            if self._window:
                self._window("", None, e["gap_since"])
            self._last_state = None
        # Idle API returning -1 means unsupported, not active. Fail closed.
        blocked = not e["available"] or e["locked"] or e["idle_ms"] < 0
        idle = not blocked and e["idle_ms"] >= self._threshold
        state = (blocked, idle)
        # Queue focus first; coordinator's gate handles blocked transitions.
        if self._window:
            from .game_processes import focused_game
            resource = "" if blocked else focused_game(e["app_id"], e.get("pid"))
            self._window(resource, e["title"] or None, e["ts"])
        if self._fullscreen:
            self._fullscreen(not blocked and e.get("fullscreen", False), e["ts"])
        if state != self._last_state and self._presence:
            self._presence(idle, blocked, e["ts"])
        self._last_state = state
        # Deliberately omit window titles from logs.
        log.debug("GNOME seq=%s app=%r idle=%s blocked=%s ts=%s",
                  e["seq"], e["app_id"], idle, blocked, e["ts"])

    def stop(self):
        self._stopped = True
        self._loop.stop()
        self._window = self._presence = self._fullscreen = None
