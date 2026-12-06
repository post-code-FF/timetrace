"""Read playback state from the active application's MPRIS player."""
import asyncio
import mimetypes
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from jeepney import DBusAddress, MessageFlag, MessageType, new_method_call
from jeepney.io.asyncio import open_dbus_router

_BUS = "org.freedesktop.DBus"
_ROOT = "org.mpris.MediaPlayer2"
_PLAYER = f"{_ROOT}.Player"
_BROWSERS = {"brave", "browser", "chrome", "chromium", "firefox", "firefox-esr", "msedge", "opera", "vivaldi", "yandex-browser"}


def _app_key(app_id: str) -> str:
    name = PurePosixPath(app_id.casefold()).name.removesuffix(".desktop").rsplit(".", 1)[-1]
    name = name.replace(" ", "-")
    return {
        "brave-browser": "brave", "google-chrome": "chrome",
        "chromium-browser": "chromium", "microsoft-edge": "msedge",
    }.get(name, name)


async def _read_playback(resource_class: str, fullscreen: bool) -> bool:
    async with open_dbus_router() as bus:
        async def call(destination, method, signature=None, body=()):
            message = new_method_call(destination, method, signature, body)
            message.header.flags |= MessageFlag.no_auto_start
            reply = await bus.send_and_get_reply(message)
            if reply.header.message_type == MessageType.method_return and reply.body:
                return reply.body[0]
            return None

        async def get(service, interface, prop):
            destination = DBusAddress("/org/mpris/MediaPlayer2", service, f"{_BUS}.Properties")
            variant = await call(destination, "Get", "ss", (interface, prop))
            return variant[1] if variant is not None else None

        active_app = _app_key(resource_class)
        names = await call(DBusAddress("/org/freedesktop/DBus", _BUS, _BUS), "ListNames") or ()
        for service in names:
            if not service.startswith(f"{_ROOT}."):
                continue
            desktop_entry = await get(service, _ROOT, "DesktopEntry")
            service_app = service.removeprefix(f"{_ROOT}.").split(".", 1)[0]
            identity = None if desktop_entry else await get(service, _ROOT, "Identity")
            if _app_key(desktop_entry or identity or service_app) != active_app:
                continue
            # Players can report fullscreen even when the compositor cannot.
            player_fullscreen = await get(service, _ROOT, "Fullscreen") is True
            if not fullscreen and not player_fullscreen:
                continue
            if await get(service, _PLAYER, "PlaybackStatus") != "Playing":
                continue
            metadata = await get(service, _PLAYER, "Metadata") or {}
            url = metadata.get("xesam:url", ("s", ""))[1]
            try:
                media_type, _ = mimetypes.guess_type(urlsplit(url).path)
            except (TypeError, ValueError):
                media_type = None
            if media_type is not None and media_type.startswith("audio/"):
                continue
            album = metadata.get("xesam:album", ("s", ""))[1]
            if media_type is None and (album or "xesam:trackNumber" in metadata):
                continue
            if player_fullscreen or active_app in _BROWSERS or (media_type and media_type.startswith("video/")):
                return True
        return False


def is_playing_fullscreen(resource_class: str, fullscreen: bool) -> bool:
    try:
        # Called by the coordinator only after the input idle threshold.
        return asyncio.run(asyncio.wait_for(_read_playback(resource_class, fullscreen), timeout=0.08))
    except (EOFError, OSError, RuntimeError, KeyError, ValueError):
        return False
