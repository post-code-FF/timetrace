"""Exchange 24×24 RGBA pixels so a peer's labels never resolve local file paths."""
import base64
from functools import lru_cache

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QImage, QPixmap

from timetrace.icons import resolve_icon
from timetrace.sync.storage import ICON_SIZE, SyncStore

ICONS_PER_REFRESH = 12


@lru_cache(maxsize=256)
def icon_from_pixels(pixels: bytes) -> QIcon:
    size = ICON_SIZE
    image = QImage(pixels, size, size, size * 4, QImage.Format.Format_RGBA8888)
    return QIcon(QPixmap.fromImage(image))


class LocalIconCollector:
    def __init__(self, store: SyncStore):
        self._store = store

    def refresh(self) -> None:
        # Keep icon extraction on Qt's GUI thread and bound the work per refresh.
        if not (self._store.setting("link") or self._store.setting("host") == "1"):
            return
        originals = self._store.icons(self._store.local.id)
        apps = {}
        for resource in self._store.recent_apps():
            apps.setdefault(self._store.app_label(resource), resource)
        catalog = {label: originals[label] for label in apps if label in originals}
        remaining = ICONS_PER_REFRESH
        for label, resource in apps.items():
            if label in catalog:
                continue
            pixmap = resolve_icon(resource).pixmap(ICON_SIZE, ICON_SIZE)
            if not pixmap.isNull():
                image = pixmap.toImage().scaled(
                    ICON_SIZE, ICON_SIZE, Qt.IgnoreAspectRatio, Qt.SmoothTransformation
                ).convertToFormat(QImage.Format.Format_RGBA8888)
                catalog[label] = base64.b64encode(image.bits()).decode("ascii")
            remaining -= 1
            if remaining == 0:
                break
        if catalog != originals:
            self._store.save_local_icons(catalog)
