"""Small bounded D-Bus clients for the desktop service, with no GUI event loop."""
from contextlib import ExitStack
from queue import Empty
from threading import Event, Thread

from jeepney import (DBusAddress, HeaderFields, MatchRule, MessageType,
                     new_error, new_method_call, new_method_return)
from jeepney.bus_messages import message_bus
from jeepney.io.threading import open_dbus_router


def reply(router, message):
    result = router.send_and_get_reply(message, timeout=3)
    if result.header.message_type == MessageType.error:
        raise RuntimeError(result.header.fields[HeaderFields.error_name])
    return result.body


def compositor(router):
    names, = reply(router, message_bus.ListNames())
    return next((n for n in ("org.kde.KWin", "org.ukui.KWin") if n in names), None)


class ScriptLoader:
    def _invoke(self, router, method, signature, *args):
        ns = "org.ukui.kwin" if self.service == "org.ukui.KWin" else "org.kde.kwin"
        address = DBusAddress("/Scripting", bus_name=self.service, interface=ns+".Scripting")
        return reply(router, new_method_call(address, method, signature, args))

    def load_and_start(self, script_path):
        from .window_kwin import _KWIN_SCRIPT_PLUGIN_NAME as plugin
        with open_dbus_router() as router:
            self.service = compositor(router)
            if not self.service:
                raise RuntimeError("KWin недоступен")
            number, = self._invoke(router, "loadScript", "ss", script_path, plugin)
            if number < 0:
                raise RuntimeError("KWin не загрузил сценарий")
            try:
                if self.service == "org.kde.KWin":
                    target = DBusAddress(f"/Scripting/Script{number}", bus_name=self.service,
                                         interface="org.kde.kwin.Script")
                    try:
                        reply(router, new_method_call(target, "run"))
                        return number
                    except RuntimeError as error:
                        if not str(error).endswith(("UnknownObject", "UnknownInterface", "UnknownMethod")):
                            raise
                ns = "org.ukui.kwin" if self.service == "org.ukui.KWin" else "org.kde.kwin"
                target = DBusAddress(f"/{number}", bus_name=self.service, interface=ns+".Scripting")
                reply(router, new_method_call(target, "run"))
                return number
            except Exception:
                self._invoke(router, "unloadScript", "s", plugin)
                raise

    def unload(self, script_id):
        from .window_kwin import _KWIN_SCRIPT_PLUGIN_NAME as plugin
        with open_dbus_router() as router:
            self._invoke(router, "unloadScript", "s", plugin)


class Listener:
    def listen(self, bus, rule, prepare, handle):
        self.done = Event()
        with ExitStack() as stack:
            router = stack.enter_context(open_dbus_router(bus))
            inbox = stack.enter_context(router.filter(rule, bufsize=512))
            prepare(router)

            def receive():
                while not self.done.is_set():
                    try:
                        message = inbox.get(timeout=.2)
                    except Empty:
                        continue
                    handle(router, message)

            thread = Thread(target=receive, daemon=True, name="timetrace-dbus")
            thread.start()
            stack.callback(thread.join, 1)
            stack.callback(self.done.set)
            self.stack = stack.pop_all()

    def unregister(self):
        if hasattr(self, "stack"):
            self.stack.close()


class WindowService(Listener):
    def register(self, on_report):
        rule = MatchRule(type="method_call", path="/ActiveWindow", interface="org.timetrace.ActiveWindow")

        def prepare(router):
            if reply(router, message_bus.RequestName("org.timetrace.App", 4)) != (1,):
                raise RuntimeError("Служба TimeTrace уже запущена")

        def handle(router, message):
            fields = message.header.fields
            expected = {"ReportWindowState":"ssib", "ReportActiveWindow":"ssi"}
            signature = expected.get(fields.get(HeaderFields.member))
            if signature and fields.get(HeaderFields.signature) == signature:
                on_report(*message.body)
                router.send(new_method_return(message))
            else:
                router.send(new_error(message, "org.freedesktop.DBus.Error.InvalidArgs"))

        self.listen("SESSION", rule, prepare, handle)


class SleepConnector(Listener):
    def subscribe_prepare_for_sleep(self, callback):
        rule = MatchRule(type="signal", interface="org.freedesktop.login1.Manager",
                         member="PrepareForSleep", path="/org/freedesktop/login1")

        def prepare(router):
            reply(router, message_bus.AddMatch("sender='org.freedesktop.login1'," + rule.serialise()))

        def handle(router, message):
            if len(message.body) == 1 and type(message.body[0]) is bool:
                callback(message.body[0])

        self.listen("SYSTEM", rule, prepare, handle)

    unsubscribe = Listener.unregister


class SnapshotLoop:
    """One outstanding call at a time. Recover from a lost bus on the next poll."""
    def __init__(self, request, accept, interval, signal=None):
        self.done = Event()
        self.pending = Event()
        self.thread = Thread(target=self._run, daemon=True, name="timetrace-shell")
        self.request, self.accept, self.interval, self.signal = request, accept, interval, signal

    def _run(self):
        while not self.done.is_set():
            try:
                with ExitStack() as stack:
                    router = stack.enter_context(open_dbus_router())
                    if self.signal:
                        rule = self.signal
                        messages = stack.enter_context(router.filter(rule))
                        reply(router, message_bus.AddMatch(rule.serialise()))
                    while not self.done.is_set():
                        self.pending.clear()
                        self.accept(reply(router, self.request()))
                        if not self.signal:
                            self.pending.wait(self.interval)
                            continue
                        import time
                        until = time.monotonic() + self.interval
                        while not self.pending.is_set() and time.monotonic() < until:
                            try:
                                messages.get(timeout=.1)
                                break
                            except Empty:
                                continue
            except Exception:
                if not self.done.is_set():
                    self.accept(())
                    self.done.wait(self.interval)

    def start(self):
        self.thread.start()

    def stop(self):
        self.done.set()
        self.pending.set()
        if self.thread.ident is not None:
            self.thread.join(3.5)
