"""Reports use exact milliseconds throughout. Only the UI rounds them."""
import time
from collections import Counter, defaultdict

from .intervals import duration, grouped, sources, union
from timetrace.sync.storage import platform_name
from .periods import DAY, Query, compare_bounds, local, split_days


def clip(parts, left, right):
    return [(max(a, left), min(b, right)) for a, b in parts if max(a, left) < min(b, right)]


def _coverage(parts, start, end):
    covered = duration(clip(parts, start, end))
    if not covered:
        return "none"
    return "full" if covered == end-start else "partial"


def _combine(states):
    values = set(states)
    if not values or values == {"full"}:
        return "full"
    return "none" if values == {"none"} else "partial"


def _comparison(current, prior, known):
    return dict(appsMs=prior, deltaMs=current-prior if known else None,
                percent=(current-prior)*100/prior if known and prior else None,
                label=("Нет данных" if not known else "" if prior else
                       "Впервые за два периода" if current else "Без изменений"))


def _sum(rows, field):
    values = [r[field] for r in rows if r[field] is not None]
    return sum(values) if values or not rows else None


def summary(conn, query: Query, now_ms, *, cached=True):
    meta = sources(conn)
    apps, coverage, active, _ = grouped(conn, meta, query, now_ms, cached=cached)
    left, right = query.start_ms, min(query.end_ms, now_ms)
    previous = compare_bounds(query, now_ms)
    rows, buckets, categories = {}, defaultdict(Counter), Counter()
    devices = {d: dict(name=name, os=os) for d, name, os in conn.execute(
        "SELECT id,name,os FROM sync_devices")}
    system = platform_name()
    for sid, item in meta.items():
        device, app, cat = item["device"], item["id"], item["category"]
        if query.devices and device not in query.devices:
            continue
        if query.tags and not set(query.tags).intersection(item["tags"]):
            continue
        row = rows.setdefault(app, dict(id=app, sourceId=sid, label=item["label"], category=cat,
                                        tags=item["tags"], devices={}, sources=[]))
        row["sources"].append((device, sid))
    selected = []
    for app, row in rows.items():
        cat = row["category"]
        runtime = cat == "games" and query.game_mode == "runtime"
        visible = not query.category or query.category == cat
        parts = []
        states, prior_states, lifetime_states, first_seen = [], [], [], []
        device_coverage = defaultdict(list)
        for device, sid in row.pop("sources"):
            observed = coverage[device, sid]
            if runtime:
                device_coverage[device].extend(observed)
                states.append(_coverage(observed, left, right))
                prior_states.append(_coverage(observed, *previous) if previous else "none")
                lifetime_states.append(_coverage(observed, 0, now_ms))
                first_seen.extend(a for a, _ in observed)
            if device in row["devices"]:
                continue
            spans = apps[device, app]
            spans = list(union(spans))
            parts.extend(spans)
            row["devices"][device] = dict(
                **devices.get(device, {"name": "Этот компьютер", "os": system}),
                appsMs=sum(b-a for a, b in clip(spans, left, right)),
                lifetimeMs=sum(b-a for a, b in spans))
        current = clip(parts, left, right)
        total = sum(b-a for a, b in current)
        categories[cat] += total
        if not visible:
            continue
        for a, b in current:
            for day, start, end in split_days(a, b, query.tz):
                buckets[day.isoformat()][cat] += end-start
        state = _combine(states)
        if runtime:
            for device, stats in row["devices"].items():
                spans = device_coverage[device]
                if not stats["appsMs"] and not clip(spans, left, right):
                    stats["appsMs"] = None
                if not stats["lifetimeMs"] and not spans:
                    stats["lifetimeMs"] = None
        row.update(coverage=state, lifetimeCoverage=_combine(lifetime_states),
                   lifetimeFirstMs=min((a for a, _ in parts), default=None),
                   lifetimeLastMs=max((b for _, b in parts), default=None), coverageStartMs=min(first_seen, default=None),
                   appsMs=None if state == "none" else total,
                   lifetimeMs=None if _combine(lifetime_states) == "none" else sum(b-a for a, b in parts),
                   previous=None)
        if previous:
            before = sum(b-a for a, b in clip(parts, *previous))
            known = state == _combine(prior_states) == "full"
            row["previous"] = _comparison(total, before, known)
        selected.append(row)
    presence = duration(clip(active, left, right))
    total = _sum(selected, "appsMs")
    comparison = None
    if previous:
        before = sum(r["previous"]["appsMs"] for r in selected)
        comparison = _comparison(total or 0, before,
                                 all(r["previous"]["deltaMs"] is not None for r in selected))
    if query.preset == "all":
        left = min(min((a for a, _ in active), default=right),
                   min((a for spans in apps.values() for a, _ in spans), default=right))
    days = max(1, (local(right-1, query.tz).date()-local(left, query.tz).date()).days+1)
    return dict(appsMs=total, presenceMs=presence,
                lifetimeMs=_sum(selected, "lifetimeMs"), previous=comparison,
                averageMs=None if total is None else round(total/days),
                coverage=_combine(r["coverage"] for r in selected),
                buckets=[dict(day=d, categories=dict(v), appsMs=sum(v.values()))
                         for d, v in sorted(buckets.items())],
                categories=dict(categories),
                apps=sorted(selected, key=lambda r: -(r["appsMs"] or 0)))


def _sessions(apps, barriers, app_id, gap, runtime):
    for (device, key), parts in apps.items():
        if key != app_id:
            continue
        current = []
        for a, b in union(parts, adjacent=False):
            if current:
                end = current[-1][1]
                if (runtime or not gap or a-end > gap*60000
                        or any(end <= ts <= a for ts in barriers[device])):
                    yield device, current
                    current = []
            current.append((a, b))
        if current:
            yield device, current


def _details(conn, query, app_id, now):
    meta = sources(conn)
    apps, _, _, barriers = grouped(conn, meta, query, now)
    runtime = query.game_mode == "runtime" and any(
        item["category"] == "games" and item["id"] == app_id for item in meta.values())
    records, items, spans = [], [], []
    for device, parts in _sessions(apps, barriers, app_id, query.gap_minutes, runtime):
        records.append(sum(b-a for a, b in parts))
        selected = clip(parts, query.start_ms, query.end_ms)
        if selected:
            a, b = parts[0][0], parts[-1][1]
            spans.extend(selected)
            items.append(dict(device=device, startMs=a, endMs=b, elapsedMs=b-a,
                              activeMs=sum(y-x for x, y in selected), crossesBoundary=parts != selected))
    return sorted(items, key=lambda r: (-r["startMs"], r["device"])), spans, max(records, default=0)


def sessions(conn, query, app_id, cursor=None, limit=50, *, now_ms=None):
    if type(limit) is not int or not 1 <= limit <= 200 or (cursor is not None and
            (type(cursor) is not int or cursor < 0)):
        raise ValueError("Неверная страница")
    now = time.time_ns()//1_000_000 if now_ms is None else now_ms
    items, _, _ = _details(conn, query, app_id, now)
    offset = cursor or 0
    stop = offset+limit
    return dict(items=items[offset:stop], nextCursor=stop if stop < len(items) else None)


def app_report(conn, query, app_id, *, now_ms=None):
    now = time.time_ns()//1_000_000 if now_ms is None else now_ms
    items, spans, record = _details(conn, query, app_id, now)
    overview = summary(conn, query, now)
    row = next(r for r in overview["apps"] if r["id"] == app_id)
    days, weekdays, hours = Counter(), [0]*7, [0]*24
    for start, end in spans:
        for day, a, b in split_days(start, end, query.tz):
            days[day] += b-a
            weekdays[day.weekday()] += b-a
            while a < b:
                dt = local(a, query.tz)
                stop = min(b, a+3600000-(dt.minute*60000+dt.second*1000+dt.microsecond//1000))
                hours[dt.hour] += stop-a
                a = stop
    best = streak = 0
    last = None
    for day in sorted(days):
        streak = streak+1 if last and day-last == DAY else 1
        best, last = max(best, streak), day
    if last != local(min(now, query.end_ms)-1, query.tz).date():
        streak = 0
    start = query.start_ms if query.preset != "all" else (row["lifetimeFirstMs"] or 0)
    count = max(1, (local(min(now, query.end_ms)-1, query.tz).date()-local(start, query.tz).date()).days+1)
    return dict(**row, averageMs=None if row["appsMs"] is None else round(row["appsMs"]/count),
                firstMs=min((a for a, _ in spans), default=None),
                lastMs=max((b for _, b in spans), default=None),
                heatmap={k.isoformat(): v for k, v in days.items()}, hours=hours, weekdays=weekdays,
                activeDays=len(days), bestDay=max(days, key=days.get).isoformat() if days else None,
                streak=streak, bestStreak=best, sessionCount=len(items), lifetimeLongestMs=record,
                longestMs=max((i["activeMs"] for i in items), default=0),
                averageSessionMs=round(sum(i["activeMs"] for i in items)/len(items)) if items else 0)
