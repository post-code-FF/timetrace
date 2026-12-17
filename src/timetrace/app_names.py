"""Человекочитаемые названия для окон игр.

Steam/Proton отдаёт окну класс ``steam_app_<id>``, Wine — имя exe-файла
(``forzahorizon6.exe``). Здесь такие классы превращаются в настоящие названия
игр: по манифестам Steam, ярлыкам сторонних игр (``shortcuts.vdf``) и
``.desktop``-файлам (Steam, PortProton, Lutris, Bottles и т. п.).
"""

import re
import sys
import threading
import time
from collections.abc import Sequence
from pathlib import Path

from timetrace.desktop_entries import application_dirs, entries, find_entry, game_executable

_STEAM_APP_RE = re.compile(r"^steam_app_(\d+)$")
_RUNGAMEID_RE = re.compile(r"steam://rungameid/(\d+)")
_ACF_NAME_RE = re.compile(r'"name"\s+"([^"]*)"')
_VDF_PATH_RE = re.compile(r'"path"\s+"([^"]*)"')
_SHORTCUT_RE = re.compile(rb"\x02appid\x00(.{4}).*?\x01appname\x00([^\x00]*)\x00", re.S | re.I)

_HOME = Path.home()
_STEAM_ROOTS = [
    _HOME / ".local" / "share" / "Steam",
    _HOME / ".steam" / "steam",
    _HOME / ".steam" / "root",
    _HOME / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
]
_DESKTOP_DIRS = application_dirs() + [
    _HOME / "Desktop",
    _HOME / "Рабочий стол",
]


class AppNameResolver:
    def __init__(
        self,
        steam_roots: Sequence[Path] | None = None,
        desktop_dirs: Sequence[Path] | None = None,
    ) -> None:
        self._steam_roots = list(steam_roots if steam_roots is not None else _STEAM_ROOTS)
        self._desktop_dirs = list(desktop_dirs if desktop_dirs is not None else _DESKTOP_DIRS)
        self._steam_names: dict[int, str] | None = None
        self._games: dict[str, str] = {}
        self._lock = threading.RLock()
        self._expires = 0
        self._steam_icons: dict[int, str] = {}
        self._exe_names: dict[str, tuple[str, str | None]] = {}
        self._cache: dict[str, str] = {}

    def display_name(self, resource_class: str, window_title: str | None = None) -> str:
        if window_title:
            return self._resolve(resource_class, window_title)
        key = resource_class
        cached = self._cache.get(key)
        if cached is None:
            cached = self._resolve(resource_class, window_title)
            if len(self._cache) >= 512:
                self._cache.clear()
            self._cache[key] = cached
        return cached

    def is_game(self, resource_class: str) -> bool:
        self._load()
        return resource_class.casefold() in self._games

    def installed_games(self):
        self._load()
        return self._games.copy()

    def cached_steam_icons(self, resource):
        match = _STEAM_APP_RE.fullmatch(resource)
        if match:
            for root in self._steam_roots:
                folder = root / "appcache/librarycache" / match.group(1)
                for path in folder.glob("*.jpg"):
                    if re.fullmatch(r"[a-fA-F0-9]{40}", path.stem):
                        yield path

    def icon_name(self, resource_class: str) -> str | None:
        """Имя иконки из .desktop-файла игры Steam (steam_icon_<id>)."""
        match = _STEAM_APP_RE.match(resource_class)
        if match:
            self._load()
            app_id = int(match.group(1))
            return self._steam_icons.get(app_id, f"steam_icon_{app_id}")
        if resource_class.casefold().endswith(".exe"):
            self._load()
            return self._exe_names.get(resource_class.casefold(), (None, None))[1]
        return None

    def _resolve(self, resource_class: str, window_title: str | None) -> str:
        if resource_class.startswith("macos:"):
            identifier = resource_class.removeprefix("macos:")
            if window_title:
                return window_title
            if sys.platform == "darwin":
                from Foundation import NSBundle, NSURL
                from timetrace.icons import macos_bundle_path

                path = macos_bundle_path(identifier)
                if path:
                    bundle = NSBundle.bundleWithURL_(NSURL.fileURLWithPath_(path))
                    if bundle:
                        name = (bundle.objectForInfoDictionaryKey_("CFBundleDisplayName")
                                or bundle.objectForInfoDictionaryKey_("CFBundleName"))
                        if name:
                            return str(name)
                    return Path(path).stem
            return identifier
        match = _STEAM_APP_RE.match(resource_class)
        if match:
            self._load()
            name = self._steam_names.get(int(match.group(1)))
            if name:
                return name
            title = (window_title or "").strip()
            return title or f"Steam App {match.group(1)}"
        if resource_class.lower().endswith(".exe"):
            self._load()
            known = self._exe_names.get(resource_class.lower())
            if known:
                return known[0]
            if sys.platform == "win32" and "\\" in resource_class:
                from timetrace.windows_apps import executable_display_name
                return executable_display_name(resource_class)
            return resource_class[: -len(".exe")]
        entry = find_entry(resource_class, self._desktop_dirs)
        if entry:
            name = entry.name()
            # Recognize the legacy launcher label found in some Sotto setups.
            if entry.desktop_id.casefold() == "io.github.trendorin.sotto" and name == "Whisper Dictation":
                return "Sotto"
            if name:
                return name
        return resource_class

    def _load(self) -> None:
        with self._lock:
            if time.monotonic() < self._expires:
                return
            names: dict[int, str] = {}
            self._games = {}
            self._steam_icons.clear()
            self._exe_names.clear()
            self._cache.clear()
            for root in dict.fromkeys(p.resolve() for p in self._steam_roots):
                self._load_steam_root(root, names)
            self._load_desktop_games(names)
            self._steam_names = names
            self._expires = time.monotonic() + 60

    def _steam_game(self, app_id):
        key = f"steam_app_{app_id}"
        self._games[key] = key

    def _load_steam_root(self, root: Path, names: dict[int, str]) -> None:
        libraries = [root / "steamapps"]
        try:
            vdf = (root / "steamapps" / "libraryfolders.vdf").read_text(errors="replace")
            libraries += [Path(p) / "steamapps" for p in _VDF_PATH_RE.findall(vdf)]
        except OSError:
            pass
        for library in libraries:
            try:
                manifests = list(library.glob("appmanifest_*.acf"))
            except OSError:
                continue
            for manifest in manifests:
                try:
                    app_id = int(manifest.stem.split("_", 1)[1])
                    text = manifest.read_text(errors="replace")
                except (OSError, ValueError, IndexError):
                    continue
                found = _ACF_NAME_RE.search(text)
                if found and found.group(1):
                    title = found.group(1)
                    names.setdefault(app_id, title)
                    if not title.casefold().startswith(("proton ", "steam linux runtime", "steamworks common", "steam runtime", "steamvr")):
                        self._steam_game(app_id)
        try:
            shortcut_files = list((root / "userdata").glob("*/config/shortcuts.vdf"))
        except OSError:
            shortcut_files = []
        for shortcuts in shortcut_files:
            try:
                data = shortcuts.read_bytes()
            except OSError:
                continue
            for raw_id, raw_name in _SHORTCUT_RE.findall(data):
                name = raw_name.decode("utf-8", errors="replace")
                if name:
                    app_id = int.from_bytes(raw_id, "little")
                    names.setdefault(app_id, name)
                    self._steam_game(app_id)

    def _load_desktop_games(self, names: dict[int, str]) -> None:
        for desktop in entries(tuple(self._desktop_dirs)):
            entry = desktop.values
            name = entry.get("Name", "").strip()
            exec_line = entry.get("Exec", "")
            if not name or not exec_line:
                continue
            icon = entry.get("Icon") or None
            is_game = "Game" in entry.get("Categories", "").split(";")
            game = _RUNGAMEID_RE.search(exec_line)
            if game:
                game_id = int(game.group(1))
                # Для сторонних игр Steam ярлык хранит 64-битный id, а окно
                # получает класс по старшим 32 битам (appid).
                app_id = game_id >> 32 if game_id > 0xFFFFFFFF else game_id
                names.setdefault(app_id, name)
                if is_game:
                    self._steam_game(app_id)
                elif entry.get("Categories"):
                    self._games.pop(f"steam_app_{app_id}", None)
                if icon:
                    self._steam_icons.setdefault(app_id, icon)
                continue
            wine = re.findall(r"([^\s/\\\"']+\.exe)\b", exec_line, re.I)
            for exe in wine:
                if is_game:
                    self._games[exe.casefold()] = exe.casefold()
                self._exe_names.setdefault(exe.lower(), (name, icon))
            if not is_game or wine:
                continue
            exe = game_executable(exec_line)
            if not exe and not entry.get("X-Flatpak"):
                continue
            resource = entry.get("StartupWMClass") or desktop.desktop_id
            aliases = (resource, desktop.desktop_id, exe, entry.get("X-Flatpak"))
            for alias in aliases:
                if alias:
                    self._games.setdefault(alias.casefold(), resource)


_default = AppNameResolver()


def display_name(resource_class: str, window_title: str | None = None) -> str:
    return _default.display_name(resource_class, window_title)


def steam_icon_name(resource_class: str) -> str | None:
    return _default.icon_name(resource_class)


def is_game(resource: str) -> bool:
    return _default.is_game(resource)


def installed_games():
    return _default.installed_games()


def cached_steam_icons(resource):
    return _default.cached_steam_icons(resource)
