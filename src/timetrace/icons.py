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


def icon_png(resource_class: str, size: int = 128) -> bytes:
    """Decode bounded local raster icons only. Never resolve a path from the UI."""
    from io import BytesIO
    from PIL import Image
    from timetrace.app_names import steam_icon_name

    if type(size) is not int or not 1 <= size <= 128 or not resource_class:
        return b""
    entry = find_desktop_entry(resource_class)
    key = (icon_name_from_desktop_entry(entry) if entry else None) or steam_icon_name(resource_class)
    name = key or resource_class.removesuffix(".desktop")
    paths = []
    if key and Path(key).is_absolute():
        paths.append(Path(key))
    elif name not in ("", ".", "..") and "/" not in name and "\\" not in name:
        for directory in data_dirs():
            for n in (128, 256, 96, 64, 48, 32, 512):
                paths.append(directory / f"icons/hicolor/{n}x{n}/apps" / (name+".png"))
            paths.append(directory / "pixmaps" / (name+".png"))
    for path in paths:
        try:
            if not path.is_file() or path.stat().st_size > 4_194_304:
                continue
            with Image.open(path, formats=("PNG", "ICO", "WEBP", "JPEG")) as img:
                if max(img.size) > 2048:
                    continue
                img.thumbnail((size, size))
                buf = BytesIO()
                img.convert("RGBA").save(buf, "PNG")
                return buf.getvalue()
        except (OSError, ValueError, Image.DecompressionBombError):
            continue
    return b""
