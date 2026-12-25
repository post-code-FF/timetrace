"""Bounded RGBA exchange for the desktop service. Only local resources are resolved."""
import base64
import logging
from hashlib import sha256
from io import BytesIO

from PIL import Image

from ..icons import icon_png
from ..statistics.intervals import identify
from .storage import ICON_SIZE


def _square(image, size):
    scaled = image.copy()
    scaled.thumbnail((size, size), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (size, size))
    canvas.paste(scaled, ((size-scaled.width)//2, (size-scaled.height)//2))
    return canvas.tobytes()


def _save(conn, device, sid, raw):
    digest = sha256(raw).hexdigest()
    conn.execute("""INSERT OR REPLACE INTO icons128(device,source_id,hash,pixels)
        SELECT ?,?,?,? WHERE NOT EXISTS (
            SELECT 1 FROM icons128 WHERE device=? AND source_id=? AND hash=?)""",
        (device, sid, digest, raw, device, sid, digest))


def capture(store, resource):
    try:
        if png := icon_png(resource):
            with Image.open(BytesIO(png)) as image:
                raw = _square(image, 128)
            device = store.local.id
            with store._connect() as conn:
                _save(conn, device, identify(device, resource), raw)
    except Exception:
        logging.warning("Не удалось сохранить значок приложения", exc_info=True)


def collect(store, offset, limit=8):
    resources = store.recent_apps()
    device = store.local.id
    old = store.icons(device)
    with store._connect() as conn:
        saved = store.saved_labels(conn, device)
    labels = {resource: saved.get(resource) or store.app_label(resource) for resource in resources}
    small = {label: old[label] for label in labels.values() if label in old}
    updates = []
    for resource in resources[offset:offset+limit]:
        png = icon_png(resource)
        if not png:
            continue
        with Image.open(BytesIO(png)) as image:
            raw = _square(image, 128)
            small[labels[resource]] = base64.b64encode(_square(image, ICON_SIZE)).decode()
        updates.append((identify(device, resource), raw))
    with store._connect() as conn:
        for sid, raw in updates:
            _save(conn, device, sid, raw)
        if old != small:
            store._save_icons(conn, store.local.id, small)
    return offset+limit if offset+limit < len(resources) else 0


def remote_png(conn, device, sid, label):
    row = conn.execute("SELECT hash,pixels FROM icons128 WHERE device=? AND source_id=?",
                       (device, sid)).fetchone()
    if row and len(row[1]) == 128**2*4 and sha256(row[1]).hexdigest() == row[0]:
        size, raw = 128, row[1]
    else:
        row = conn.execute("SELECT catalog FROM sync_icons WHERE device=?", (device,)).fetchone()
        if not row:
            return b""
        import json
        size = ICON_SIZE
        raw = base64.b64decode(json.loads(row[0]).get(label, ""), validate=True)
        if len(raw) != size**2*4:
            return b""
    buffer = BytesIO()
    Image.frombytes("RGBA", (size, size), raw).save(buffer, "PNG")
    return buffer.getvalue()
