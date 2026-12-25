"""Negotiated streams use a different cursor per owner, hub and kind."""
import base64
import json
import secrets
from hashlib import sha256

from timetrace.app_names import is_game
from timetrace.catalog import CATEGORIES, classify, identify, refine
from timetrace.statistics.intervals import owner
from .changes import apply_operation
from .storage import SyncStore, valid_number, valid_id, validate_rows

FEATURES = ("runs", "coverage", "sources", "gameInfo", "appInfo", "changes", "icons128", "archive")
TABLE = {"runs":"game_runs", "coverage":"game_coverage"}


def negotiate(local, peer):
    if not isinstance(peer, (list, tuple, set)):
        return set()
    return set(local).intersection(k for k in peer if isinstance(k,str) and k in FEATURES)


def cursors(conn, hub):
    return {f"{device}/{kind}":cursor for device,kind,cursor in conn.execute(
        "SELECT owner,stream,cursor FROM extension_cursors WHERE hub=?", (hub,))}


def _archive(conn, hub):
    return {d for d, in conn.execute("SELECT owner FROM transfers WHERE hub=?", (hub,))}


def _snapshot(conn, old):
    return conn.execute("""SELECT d.id,d.name,d.os,count(h.id),max(h.id),max(h.end_ts)
        FROM sync_devices d JOIN sync_history h ON d.id=h.device
        WHERE d.hub=? GROUP BY d.id ORDER BY d.id""", (old,)).fetchall()


def preview_transfer(conn, old_hub, new_hub):
    if old_hub == new_hub or not old_hub or not new_hub:
        raise ValueError("Укажите другой центр")
    rows = _snapshot(conn, old_hub)
    key = secrets.token_hex(16)
    conn.execute("INSERT INTO transfer_previews VALUES(?,?,?,?)",
                 (key, old_hub,new_hub,json.dumps(rows)))
    return dict(id=key, devices=[r[0] for r in rows], records=sum(r[3] for r in rows))


def transfer(conn, preview_id):
    row = conn.execute("SELECT old_hub,new_hub,snapshot FROM transfer_previews WHERE id=?",
                       (preview_id,)).fetchone()
    if not row or json.dumps(_snapshot(conn,row[0])) != row[2]:
        raise ValueError("Состав архива изменился, повторите просмотр")
    devices = [r[0] for r in json.loads(row[2])]
    conn.executemany("""INSERT OR IGNORE INTO transfers(hub,owner,kind,id)
        SELECT ?,device,kind,id FROM sync_history WHERE device=?""", [(row[1],d) for d in devices])
    conn.execute("DELETE FROM transfer_previews WHERE id=?", (preview_id,))
    return dict(devices=devices)


def _refresh_public_apps(conn, relay):
    """Track automatic names/categories independently of the interval cursors."""
    from timetrace.statistics.intervals import raw_sources

    me = owner(conn)
    devices = {me}
    if relay:
        devices.update(d for d, in conn.execute("SELECT id FROM sync_devices WHERE token_hash IS NOT NULL"))
    conn.execute("""CREATE TABLE IF NOT EXISTS sync_public_apps(
        revision INTEGER PRIMARY KEY AUTOINCREMENT, device TEXT, source_id TEXT,
        label TEXT, category TEXT, UNIQUE(device,source_id))""")
    previous = {(d, sid): (label, category) for d, sid, label, category in conn.execute(
        "SELECT device,source_id,label,category FROM sync_public_apps")}
    games = set(conn.execute("SELECT DISTINCT device,source_id FROM game_runs"))
    updates = []
    for sid, item in raw_sources(conn).items():
        device, resource = item["device"], item["resource"]
        # Unmapped legacy history only has a public label, not a stable ID.
        if device not in devices or (device != me and resource is not None):
            continue
        label = item["label"][:512]
        category = item["category"]
        if category == "uncategorized":
            game = (device, sid) in games or (device == me and resource and is_game(resource))
            category = "games" if game else classify(resource or label)
        if previous.get((device, sid)) != (label, category):
            updates.append((device, sid, label, category))
    if updates:
        conn.executemany("""INSERT OR REPLACE INTO sync_public_apps(device,source_id,label,category)
            VALUES(?,?,?,?)""", updates)


def _stream(conn, hub, device, kind, after, local, relay):
    if kind == "sources":
        if local:
            saved = SyncStore.saved_labels(conn, device)
            for seq, resource in conn.execute("SELECT id,resource_class FROM app_intervals "
                    "WHERE id>? AND end_ts IS NOT NULL ORDER BY id LIMIT 256", (after,)):
                yield seq, [seq,identify(device,resource),saved.get(resource) or SyncStore.app_label(resource)]
        else:
            for seq, sid, label in conn.execute(
                    "SELECT i.id,i.source_id,a.label FROM interval_sources i JOIN app_sources a "
                    "USING(source_id,device) WHERE i.device=? AND i.kind='a' AND i.id>? ORDER BY i.id LIMIT 256",
                    (device,after)):
                yield seq, [seq,sid,label]
    elif kind == "appInfo":
        for rev, sid, label, category in conn.execute(
                "SELECT revision,source_id,label,category FROM sync_public_apps "
                "WHERE device=? AND revision>? ORDER BY revision LIMIT 256", (device, after)):
            yield rev, [sid, label, category]
    elif kind == "gameInfo":
        # Runs can exist without focus. Send public labels, never local paths.
        from timetrace.statistics.intervals import raw_sources
        games = conn.execute("SELECT id,source_id FROM game_runs WHERE device=? AND id>? "
                             "ORDER BY id LIMIT 256", (device, after)).fetchall()
        meta = raw_sources(conn) if games else {}
        for seq, sid in games:
            if sid in meta and meta[sid]["device"] == device:
                yield seq, [sid, meta[sid]["label"][:512]]
    elif kind in TABLE:
        table = TABLE[kind]
        for rev, *row in conn.execute(
                f"SELECT revision,t.id,source_id,start_ts,end_ts,checkpoint,version "
                f"FROM {table} t JOIN {table}_changes c USING(device,id) WHERE t.device=? "
                "AND revision>? ORDER BY revision LIMIT 256", (device,after)):
            yield rev, row
    elif kind == "icons128":
        for rev,sid,digest,pixels in conn.execute("SELECT revision,source_id,hash,pixels FROM icons128 "
                "WHERE device=? AND revision>? ORDER BY revision LIMIT 4", (device,after)):
            yield rev, [sid,digest,base64.b64encode(pixels).decode()]
    elif kind == "archive":
        for rev, *row in conn.execute("""
            SELECT t.revision,t.owner,d.name,d.os,t.kind,h.id,h.start_ts,h.end_ts,h.label
            FROM transfers t JOIN sync_history h ON h.device=t.owner AND h.kind=t.kind AND h.id=t.id
            JOIN sync_devices d ON d.id=t.owner WHERE t.hub=? AND t.revision>? AND t.owner=?
            ORDER BY t.revision LIMIT 256""", (hub,after,device)):
            yield rev, row


def outgoing(conn, hub, known, features, *, relay=False):
    me = owner(conn)
    if "appInfo" in features:
        # Finish the cache write before yielding any packet to the network.
        conn.execute("SAVEPOINT public_apps")
        try:
            _refresh_public_apps(conn, relay)
        except Exception:
            conn.execute("ROLLBACK TO public_apps")
            raise
        finally:
            conn.execute("RELEASE public_apps")
    archive = _archive(conn,hub)
    devices = {me} | archive
    if relay:
        devices.update(d for d, in conn.execute("SELECT id FROM sync_devices WHERE token_hash IS NOT NULL"))
    for device in sorted(devices):
        streams = [k for k in FEATURES if k in features and k != "changes"]
        if device in archive and device != me:
            streams = ["archive"] if "archive" in features else []
        else:
            streams = [k for k in streams if k != "archive"]
        for kind in streams:
            after = known.get(f"{device}/{kind}", 0)
            if not valid_number(after):
                raise ValueError("Неверный курсор")
            batch, size, last = [], 0, after
            for rev, row in _stream(conn,hub,device,kind,after,device == me,relay):
                n = len(json.dumps(row).encode())
                if size+n > 512*1024:
                    break
                batch.append(row)
                size += n
                last = rev
            if batch:
                yield dict(owner=device, stream=kind, cursor=last, rows=batch)

    if "changes" in features:
        yield from _ordered_changes(conn, hub, (devices - archive) | {me}, known)


def _ordered_changes(conn, hub, devices, known):
    # A custom category or a parent edit may come from another author.
    # Preserve the hub's commit order while keeping per-author resumable cursors.
    after = {d: known.get(f"{d}/changes", 0) for d in devices}
    if not all(map(valid_number, after.values())):
        raise ValueError("Неверный курсор")
    current, batch, size, last = None, [], 0, 0
    count = 0
    for rev, author, body in conn.execute(
            "SELECT revision,origin,body FROM change_log WHERE hub=? AND revision>? ORDER BY revision",
            (hub, min(after.values()))):
        if author not in after or rev <= after[author]:
            continue
        length = len(body.encode())
        if batch and (current != author or size+length > 512*1024 or len(batch) == 256):
            yield dict(owner=current, stream="changes", cursor=last, rows=batch)
            batch, size = [], 0
            count += 1
            if count == 256:
                return
        current, last = author, rev
        batch.append(json.loads(body))
        size += length
    if batch:
        yield dict(owner=current, stream="changes", cursor=last, rows=batch)


def accept(conn, hub, packet, expected=None):
    device, kind, cursor, rows = (packet.get(k) for k in ("owner","stream","cursor","rows"))
    if (not valid_id(device) or (expected and device != expected and kind != "archive") or not valid_number(cursor)
            or not isinstance(rows, list) or not 1 <= len(rows) <= 256):
        raise ValueError("Неверный пакет")
    if device == owner(conn) or cursor <= cursors(conn,hub).get(f"{device}/{kind}",0):
        return
    if kind == "sources":
        # v1 may still be catching up. Do not acknowledge mappings ahead of history.
        available = conn.execute("SELECT max(id) FROM sync_history WHERE device=? AND kind='a'",
                                 (device,)).fetchone()[0] or 0
        rows = [r for r in rows if r[0] <= available]
        if not rows:
            return
        cursor = rows[-1][0]
    conn.execute("SAVEPOINT receive_stream")
    try:
        for row in rows:
            if kind == "archive":
                archived, name, system, stream, *interval = row
                if (archived != device or stream not in ("p","a")
                        or not all(isinstance(s,str) and 0<len(s)<=128 for s in (name, system))):
                    raise ValueError("Недопустимый архив")
                validate_rows(stream, [interval])
                if conn.execute("SELECT 1 FROM sync_devices WHERE id=? AND token_hash IS NOT NULL",
                                (device,)).fetchone():
                    raise ValueError("История уже поступает с устройства")
                conn.execute("INSERT OR IGNORE INTO sync_devices VALUES(?,?,?,0,'{}',NULL,?)",
                             (device,name,system,hub))
                conn.execute("INSERT OR IGNORE INTO sync_history VALUES(?,?,?,?,?,?)",
                             (device,stream,*interval))
                if expected:
                    conn.execute("INSERT OR IGNORE INTO transfers(hub,owner,kind,id) VALUES(?,?,?,?)",
                                 (hub,device,stream,interval[0]))
            elif kind == "changes":
                if row.get("origin") != device:
                    raise ValueError("Неверный источник")
                apply_operation(conn,hub,row)
            elif kind == "sources":
                seq,sid,label = row
                if not (valid_number(seq) and isinstance(sid,str) and len(sid)==64
                        and isinstance(label,str) and 0<len(label)<=512):
                    raise ValueError("Недопустимый источник")
                if not conn.execute("SELECT 1 FROM sync_history WHERE device=? AND kind='a' AND id=?",
                                    (device,seq)).fetchone():
                    raise ValueError("Нет записи истории")
                refine(conn,device,seq,sid,label)
            elif kind in ("gameInfo", "appInfo"):
                if kind == "gameInfo":
                    sid, label = row
                    category = "games"
                else:
                    sid, label, category = row
                    if not isinstance(category, str) or category not in CATEGORIES:
                        raise ValueError("Недопустимая категория")
                if not (isinstance(sid, str) and len(sid) == 64 and
                        isinstance(label, str) and 0 < len(label) <= 512):
                    raise ValueError("Недопустимое приложение")
                conn.execute("""INSERT INTO app_sources(source_id,device,label,auto_category)
                    VALUES(?,?,?,?) ON CONFLICT(source_id) DO UPDATE SET
                    label=excluded.label,auto_category=excluded.auto_category
                    WHERE device=excluded.device""",
                    (sid, device, label, category))
            elif kind in TABLE:
                seq,sid,a,b,checkpoint,version = row
                if not (all(map(valid_number,(seq,a,checkpoint,version))) and a<=checkpoint
                        and (b is None or valid_number(b) and b>=a)
                        and isinstance(sid,str) and 0<len(sid)<=128):
                    raise ValueError("Неверный интервал")
                table = TABLE[kind]
                conn.execute(f"INSERT INTO {table} VALUES(?,?,?,?,?,?,?) ON CONFLICT(device,id) "
                             "DO UPDATE SET end_ts=excluded.end_ts,checkpoint=excluded.checkpoint,"
                             "version=excluded.version WHERE version<excluded.version", (device,*row))
            elif kind == "icons128":
                sid,digest,raw = row
                pixels = base64.b64decode(raw, validate=True)
                if len(pixels)!=128*128*4 or sha256(pixels).hexdigest()!=digest:
                    raise ValueError("Недопустимая иконка")
                conn.execute("INSERT OR REPLACE INTO icons128(device,source_id,hash,pixels) VALUES(?,?,?,?)",
                             (device,sid,digest,pixels))
            else:
                raise ValueError("Неизвестный поток")
        conn.execute("INSERT OR REPLACE INTO extension_cursors VALUES(?,?,?,?)", (hub,device,kind,cursor))
    except Exception:
        conn.execute("ROLLBACK TO receive_stream")
        raise
    finally:
        conn.execute("RELEASE receive_stream")


def send_streams(store, frames, hub, features, known, *, relay=False, upload=True, skip=None):
    if not isinstance(known, dict):
        raise ValueError("Неверные курсоры")
    more = False
    if upload:
        with store._connect() as conn:
            for packet in outgoing(conn, hub, known, features, relay=relay):
                if packet["owner"] != skip:
                    frames.send({"type":"extension", **packet})
                    more |= _full_batch(packet)
    frames.send({"type":"complete"})
    return more


def _full_batch(packet):
    limit = 4 if packet["stream"] == "icons128" else 256
    return len(packet["rows"]) >= limit


def receive_streams(store, frames, hub, features, expected=None):
    more = False
    for _ in range(1024):
        packet = frames.receive()
        if packet.get("type") == "complete":
            return more
        kind = packet.get("stream")
        if packet.get("type") != "extension" or kind not in features:
            raise ValueError("Недопустимый поток")
        with store._connect() as conn:
            accept(conn, hub, packet, expected)
        more |= _full_batch(packet)
    raise ValueError("Слишком много пакетов")
