"""Read-only projection of local, confirmed remote and still-live intervals."""
import json
from collections import defaultdict
from hashlib import sha256
from itertools import chain

from timetrace.sync.storage import SyncStore


def identify(device, resource):
    return sha256(f"{device}\0{resource}".encode()).hexdigest()


def owner(conn):
    return conn.execute("SELECT value FROM sync_settings WHERE key='id'").fetchone()[0]


def union(parts, *, adjacent=True):
    start = end = None
    for a, b in sorted(parts):
        if b <= a:
            continue
        if end is None or a > end or (not adjacent and a == end):
            if end is not None:
                yield start, end
            start = a
        end = b if end is None else max(b, end)
    if end is not None:
        yield start, end


def duration(parts):
    return sum(b-a for a, b in union(parts))


def raw_sources(conn):
    result = {key: dict(id=key, sourceId=key, device=device, label=label,
                      category=category, tags=[], resource=resource)
            for key, device, resource, label, category in conn.execute(
                "SELECT source_id,device,resource,label,auto_category FROM app_sources")}
    me = owner(conn)
    resources = {(v["device"], v["resource"]) for v in result.values()}
    for device, resource in conn.execute("""
        SELECT ?,resource_class FROM app_intervals GROUP BY resource_class
        UNION SELECT h.device,h.label FROM sync_history h
        LEFT JOIN interval_sources s USING(device,kind,id)
        WHERE h.kind='a' AND s.source_id IS NULL GROUP BY h.device,h.label
    """, (me,)):
        key = identify(device, resource)
        if key not in result and (device, resource) not in resources:
            result[key] = dict(id=key, sourceId=key, device=device, resource=resource,
                               label=SyncStore.app_label(resource) if device == me else resource,
                               category="uncategorized", tags=[])
    return result


def sources(conn):
    from timetrace.catalog import project
    meta = raw_sources(conn)
    for device, kind, _, _, _, label, sid in _remote_live(conn):
        if kind == "a" and sid not in meta:
            meta[sid] = dict(id=sid, sourceId=sid, device=device, label=label,
                             category="uncategorized", tags=[], resource=label)
    return project(conn, meta)


def _remote_live(conn):
    for device, raw, observed in conn.execute("SELECT id,live,observed FROM sync_devices"):
        for kind, (seq, a, b, label) in json.loads(raw).items():
            if not conn.execute("SELECT 1 FROM sync_history WHERE device=? AND kind=? AND id=?",
                                (device, kind, seq)).fetchone():
                # Open intervals only carry a public name until the owner closes them.
                # Reuse the mapped ID only for an unambiguous match on this device.
                sid = None
                if kind == "a":
                    matches = conn.execute("SELECT source_id FROM app_sources WHERE device=? "
                                           "AND label=? AND resource IS NULL LIMIT 2", (device, label)).fetchall()
                    sid = matches[0][0] if len(matches) == 1 else identify(device, label)
                yield device, kind, seq, a, min(b, observed), label, sid


def intervals(conn, meta, start, end, *, live=True, include_presence=True, only_live=False):
    """Yield (device, kind, source or state, start, end). No window titles."""
    me = owner(conn)
    by_resource = {(v["device"], v["resource"]): k for k, v in meta.items()}
    keys = {}

    def resolve(device, resource):
        pair = device, resource
        if pair not in keys:
            key = by_resource.get(pair) or identify(device, resource)
            if key not in meta:
                label = SyncStore.app_label(resource) if device == me else resource
                meta[key] = dict(id=key, sourceId=key, label=label, device=device,
                                 category="uncategorized", tags=[], resource=resource)
            keys[pair] = key
        return keys[pair]

    where = ("end_ts IS NULL" if only_live else
             "(end_ts IS NULL OR end_ts>?)" if live else "end_ts>?")
    args = (end,) if only_live else (end, start)
    for table, kind, col in (("app_intervals", "a", "resource_class"),
                             ("presence_intervals", "p", "state")):
        if kind == "p" and not include_presence:
            continue
        for label, a, b in conn.execute(
                f"SELECT {col},start_ts,end_ts FROM {table} WHERE start_ts<? AND {where}", args):
            b = end if b is None else min(end, b)
            if b > max(a, start):
                yield me, kind, resolve(me, label) if kind == "a" else label, max(start, a), b
    remote = () if only_live else conn.execute(
        "SELECT h.device,h.kind,h.id,h.start_ts,h.end_ts,h.label,s.source_id FROM sync_history h "
        "LEFT JOIN interval_sources s USING(device,kind,id) WHERE h.start_ts<? AND h.end_ts>?",
        (end, start))
    pending = _remote_live(conn) if live else ()
    for device, kind, seq, a, b, label, source in chain(remote, pending):
        if min(b, end) <= max(a, start) or (kind == "p" and not include_presence):
            continue
        if kind == "a":
            label = source if source in meta else resolve(device, label)
        yield device, kind, label, max(start, a), min(end, b)
    for table, kind in (("game_runs", "run"), ("game_coverage", "coverage")):
        for device, source, a, b in conn.execute(
                f"SELECT device,source_id,start_ts,coalesce(end_ts,checkpoint) FROM {table} "
                f"WHERE start_ts<? AND {where}", args):
            if min(b, end) > max(a, start):
                yield device, kind, source, max(a, start), min(b, end)


def grouped(conn, meta, query, now, *, cached=False):
    """Resolve grouping before union, leaving independent devices separate."""
    apps, coverage, barriers = defaultdict(list), defaultdict(list), defaultdict(list)
    active = []
    from .rollups import summary_intervals
    stream = summary_intervals(conn, meta, query, now) if cached else intervals(conn, meta, 0, now)
    for device, kind, source, a, b in stream:
        if query.devices and device not in query.devices:
            continue
        if kind == "p":
            if source == "active":
                active.append((a, b))
            elif source == "sleep":
                barriers[device].append(a)
            continue
        entry = meta.get(source)
        if not entry:
            continue
        if kind == "coverage":
            coverage[device, source].append((a, b))
        elif (kind == "run") == (query.game_mode == "runtime" and entry["category"] == "games"):
            apps[device, entry["id"]].append((a, b))
    for device, ts in conn.execute("SELECT device,ts FROM session_breaks"):
        barriers[device].append(ts)
    return apps, coverage, active, barriers
