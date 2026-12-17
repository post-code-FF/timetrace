import os
import subprocess
from functools import lru_cache
from time import monotonic
import sys
from glob import escape
from collections.abc import Sequence
from pathlib import Path
from typing import Callable

from timetrace.desktop_entries import data_dirs, find_entry, read_entry

_icon_cache: dict[str, object] = {}


def find_desktop_entry(resource_class: str, search_dirs: Sequence[Path] | None = None) -> Path | None:
    entry = find_entry(resource_class, search_dirs)
    return entry.path if entry else None


def icon_name_from_desktop_entry(entry_path: Path) -> str | None:
    return read_entry(entry_path).get("Icon") or None


def resolve_icon(resource_class: str, icon_loader: Callable[[str], object] | None = None):
    if resource_class in _icon_cache:
        return _icon_cache[resource_class]

    if sys.platform == "darwin" and resource_class.startswith("macos:") and icon_loader is None:
        from PySide6.QtCore import QFileInfo
        from PySide6.QtWidgets import QFileIconProvider

        path = macos_bundle_path(resource_class.removeprefix("macos:"))
        if path:
            icon = QFileIconProvider().icon(QFileInfo(path))
            if not icon.pixmap(24, 24).isNull():
                _icon_cache[resource_class] = icon
                return icon
        return fallback_icon()

    loader = icon_loader or _real_icon_loader
    from timetrace.app_names import steam_icon_name

    entry = find_desktop_entry(resource_class)
    icon_name = icon_name_from_desktop_entry(entry) if entry else None
    if icon_name is None:
        icon_name = steam_icon_name(resource_class)
    icon = loader(icon_name or resource_class.removesuffix(".desktop"))
    if icon_loader is None and icon.pixmap(24, 24).isNull():
        icon = fallback_icon()
    _icon_cache[resource_class] = icon
    return icon


def macos_bundle_path(identifier: str) -> str | None:
    from AppKit import NSWorkspace

    if Path(identifier).is_absolute():
        return identifier if Path(identifier).is_dir() else None
    url = NSWorkspace.sharedWorkspace().URLForApplicationWithBundleIdentifier_(identifier)
    return str(url.path()) if url else None


def _real_icon_loader(icon_name: str):
    from PySide6.QtGui import QIcon

    path = Path(icon_name)
    if path.is_absolute():
        if sys.platform == "win32" and path.suffix.lower() in (".exe", ".dll"):
            from PySide6.QtCore import QFileInfo
            from PySide6.QtWidgets import QFileIconProvider
            icon = QFileIconProvider().icon(QFileInfo(str(path)))
            if not icon.pixmap(24, 24).isNull():
                return icon
        return QIcon(str(path))
    icon = QIcon.fromTheme(icon_name)
    if not icon.pixmap(24, 24).isNull():
        return icon
    # Frozen Qt and minimal desktops may not know the host icon theme.
    # Search exported icon roots and pixmaps as well, including Flatpak/Snap.
    roots = [Path.home() / ".icons"] + [p / "icons" for p in data_dirs()]
    for root in roots:
        for suffix in ("", ".png", ".svg", ".svgz", ".xpm"):
            filename = icon_name + suffix
            if "/" in filename or filename in (".", ".."):
                continue
            for candidate in sorted(root.glob(f"*/*/*/{escape(filename)}")) + [root / filename]:
                if candidate.is_file():
                    found = QIcon(str(candidate))
                    if not found.pixmap(24, 24).isNull():
                        return found
    for root in data_dirs():
        for suffix in ("", ".png", ".svg", ".svgz", ".xpm"):
            candidate = root / "pixmaps" / (icon_name + suffix)
            if candidate.is_file():
                found = QIcon(str(candidate))
                if not found.pixmap(24, 24).isNull():
                    return found
    return icon


def fallback_icon():
    from importlib import resources
    from PySide6.QtGui import QIcon

    return QIcon(str(resources.files("timetrace.assets") / "application.svg"))


def app_icon():
    """Иконка приложения: встроенный файл, а если его нет — иконка из темы."""
    from importlib import resources

    from PySide6.QtGui import QIcon

    icon_name = "macos-icon.png" if sys.platform == "darwin" else "icon.png"
    icon_file = resources.files("timetrace.assets") / icon_name
    if icon_file.is_file():
        return QIcon(str(icon_file))
    return QIcon.fromTheme("timetrace")


def _theme():
    import configparser
    config = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
    for filename, section, key in (("kdeglobals", "Icons", "Theme"),
                                   ("gtk-3.0/settings.ini", "Settings", "gtk-icon-theme-name")):
        parser = configparser.ConfigParser(interpolation=None, strict=False)
        try:
            parser.read(config / filename, encoding="utf-8")
            value = parser.get(section, key, fallback="")
            if value and Path(value).name == value and value not in (".", ".."):
                return value
        except (configparser.Error, OSError, UnicodeError):
            pass
    return "breeze"


@lru_cache(maxsize=2)
def _icon_dirs(dirs, home, generation):
    # Support both 64x64/apps (hicolor) and apps/64 (Breeze).
    roots = [home / ".icons", *(d / "icons" for d in dirs)]
    theme = _theme()
    result = []
    sizes = ("128x128", "scalable", "128", "96x96", "96", "64x64", "64", "256x256",
             "48x48", "48", "512x512", "32x32", "32")
    def priority(path):
        size = path.parent.name if path.name == "apps" else path.name
        return sizes.index(size) if size in sizes else len(sizes)
    for name in dict.fromkeys(("hicolor", theme, "breeze", "Adwaita", "AdwaitaLegacy")):
        for root in roots:
            base = root / name
            paths = [*base.glob("*/apps"), *base.glob("apps/*"), *base.glob("*/legacy")]
            result.extend(sorted(paths, key=priority))
    result.extend(roots)
    result.extend(d / "pixmaps" for d in dirs)
    return tuple(p for p in result if p.is_dir())


def _icon_paths(resource, key):
    if key and Path(key).is_absolute():
        yield Path(key)
    names = [key, resource.removesuffix(".desktop"), resource.casefold().removesuffix(".desktop")]
    if resource.startswith("org.kde.") and '/' not in resource:
        names.append(resource.removesuffix(".desktop").rsplit(".", 1)[-1])
    directories = _icon_dirs(tuple(data_dirs()), Path.home(), int(monotonic() // 60))
    for name in dict.fromkeys(names):
        if not name or name in (".", "..") or "/" in name or "\\" in name:
            continue
        for directory in directories:
            for suffix in (".png", ".svg", ".svgz", ".xpm", ".ico", ""):
                candidate = directory / (name + suffix)
                if candidate.is_file():
                    yield candidate
    from timetrace.app_names import cached_steam_icons
    yield from cached_steam_icons(resource)


@lru_cache(maxsize=48)
def _decode(path, size, modified):
    from io import BytesIO
    from PIL import Image
    from timetrace.subprocess_env import system_subprocess_env

    source = path
    if path.suffix.casefold() in (".svg", ".svgz"):
        # No base URI: the renderer cannot load adjacent files from a desktop icon.
        result = subprocess.run(["rsvg-convert", "-a", "-w", str(size), "-h", str(size)],
                                input=path.read_bytes(), stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env=system_subprocess_env(),
                                check=True, timeout=3)
        source = BytesIO(result.stdout)
    with Image.open(source, formats=("PNG", "ICO", "WEBP", "JPEG", "XPM")) as image:
        if max(image.size) > 2048:
            return b""
        image.thumbnail((size, size), Image.Resampling.LANCZOS)
        buf = BytesIO()
        image.convert("RGBA").save(buf, "PNG")
        return buf.getvalue()


def icon_png(resource_class: str, size: int = 128) -> bytes:
    """Resolve local desktop metadata only. Never take a path from the UI."""
    from PIL import Image
    from timetrace.app_names import steam_icon_name

    if type(size) is not int or not 1 <= size <= 128 or not resource_class:
        return b""
    entry = find_entry(resource_class)
    key = (entry.values.get("Icon") if entry else None) or steam_icon_name(resource_class)
    for path in _icon_paths(resource_class, key):
        try:
            if not path.is_file() or (stat := path.stat()).st_size > 4_194_304:
                continue
            if png := _decode(path, size, stat.st_mtime_ns):
                return png
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, subprocess.SubprocessError):
            continue
    return b""
