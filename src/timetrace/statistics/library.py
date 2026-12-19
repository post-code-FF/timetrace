"""Small list responses. Retain one end time per device/app, not the whole history."""
from collections import defaultdict
from heapq import merge
from operator import itemgetter

from .intervals import _remote_live, identify, owner, sources


def _screen(conn, meta, now):
    me = owner(conn)
    by_resource = {(v["device"], v["resource"]): sid for sid, v in meta.items()}
    local_apps = conn.execute(
        "SELECT ?, 'a', resource_class, start_ts, coalesce(end_ts,?), NULL FROM app_intervals "
        "WHERE start_ts<? ORDER BY start_ts", (me, now, now))
    presence = conn.execute(
        "SELECT ?, 'p', state, start_ts, coalesce(end_ts,?), NULL FROM presence_intervals "
        "WHERE state='active' AND start_ts<? ORDER BY start_ts", (me, now, now))
    remote = conn.execute(
        "SELECT h.device,h.kind,h.label,h.start_ts,h.end_ts,s.source_id FROM sync_history h "
        "LEFT JOIN interval_sources s USING(device,kind,id) WHERE h.start_ts<? ORDER BY h.start_ts", (now,))
    live = sorted(((d, k, label, a, b, sid) for d, k, _, a, b, label, sid in _remote_live(conn)),
                  key=itemgetter(3))
    for device, kind, label, start, end, sid in merge(local_apps, presence, remote, live, key=itemgetter(3)):
        if kind == "p":
            if label == "active":
                yield device, None, start, end
        elif kind == "a":
            if sid not in meta:
                sid = by_resource.get((device, label)) or identify(device, label)
            yield device, sid, start, end


def library(conn, query, now):
    meta = sources(conn)
    games = query.game_mode == "runtime"
    rows = {}
    local = owner(conn)
    for sid, item in meta.items():
        if query.devices and item["device"] not in query.devices:
            continue
        if games and item["category"] != "games":
            continue
        row = rows.setdefault(item["id"], dict(id=item["id"], label=item["label"], sourceId=sid,
            category=item["category"], appsMs=0, lifetimeMs=0, lifetimeLastMs=None))
        if item["device"] == local:
            row["sourceId"] = sid
    if games:
        stream = conn.execute(
            "SELECT device,source_id,start_ts,coalesce(end_ts,checkpoint) FROM game_runs "
            "WHERE start_ts<? ORDER BY device,start_ts", (now,))
    else:
        stream = _screen(conn, meta, now)
    ends = defaultdict(int)
    presence = 0
    for device, sid, start, end in stream:
        if query.devices and device not in query.devices:
            continue
        app = meta.get(sid, {}).get("id") if sid is not None else None
        if sid is not None and app not in rows:
            continue
        # Device presence is a union across devices. App totals sum per device.
        key = (device, app) if app else None
        start, end = max(start, ends[key]), min(end, now)
        if end <= start:
            continue
        ends[key] = end
        selected = max(0, min(query.end_ms, end) - max(query.start_ms, start))
        if app is None:
            presence += selected
        else:
            row = rows[app]
            row["appsMs"] += selected
            row["lifetimeMs"] += end-start
            row["lifetimeLastMs"] = max(row["lifetimeLastMs"] or 0, end)
    if games:
        for row in rows.values():
            if not row["lifetimeMs"]:
                row["lifetimeMs"] = row["appsMs"] = None
    return dict(appsMs=sum(r["appsMs"] or 0 for r in rows.values()), presenceMs=presence,
                apps=sorted(rows.values(), key=lambda r: -(r["appsMs"] or 0)))
