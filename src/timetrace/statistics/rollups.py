"""One cache per local viewing zone. A dirty cache never serves partial totals."""
import json
from collections import defaultdict

from .intervals import intervals, sources, union
from .periods import DAY, compare_bounds, local, midnight, split_days


def _zone(conn):
    row = conn.execute("SELECT value FROM sync_settings WHERE key='rollup_zone'").fetchone()
    return row and row[0]


def ready(conn, tz):
    return _zone(conn) == tz and not conn.execute("SELECT 1 FROM dirty_ranges LIMIT 1").fetchone()


def rebuild_chunk(conn, limit, tz="UTC"):
    """Build at most limit consecutive calendar days. Caller owns the connection."""
    if limit < 1:
        raise ValueError(limit)
    if _zone(conn) != tz:
        from timetrace.migrations import _seed
        with conn:
            conn.execute("DELETE FROM daily_totals")
            conn.execute("INSERT OR REPLACE INTO sync_settings VALUES('rollup_zone',?)", (tz,))
            _seed(conn)
            for table in ("game_runs", "game_coverage"):
                conn.execute(f"""INSERT INTO dirty_ranges(device,start_ts,end_ts)
                    SELECT device,min(start_ts),max(end_ts) FROM {table}
                    WHERE end_ts>start_ts GROUP BY device""")
    stamp, first, last = conn.execute(
        "SELECT max(revision),min(start_ts),max(end_ts) FROM dirty_ranges").fetchone()
    if stamp is None:
        return 0
    day = local(first, tz).date()
    start, end = midnight(day, tz), midnight(day+limit*DAY, tz)
    totals = defaultdict(list)
    meta = sources(conn)
    for device, kind, key, a, b in intervals(conn, meta, start, end, live=False):
        if kind == "p" and key != "active":
            continue
        for date, left, right in split_days(a, b, tz):
            totals[device, key, kind, date.isoformat()].append((left, right))
    rows = []
    for key, parts in totals.items():
        merged = list(union(parts))
        rows.append((*key, tz, sum(b-a for a, b in merged), merged[0][0], merged[-1][1],
                     stamp, json.dumps(merged) if key[2] != "a" or len(merged)>1 else None))
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if _zone(conn) != tz or conn.execute(
                "SELECT max(revision) FROM dirty_ranges").fetchone()[0] != stamp:
            return 1
        conn.execute("DELETE FROM daily_totals WHERE tz=? AND day>=? AND day<?",
                     (tz, day.isoformat(), (day+limit*DAY).isoformat()))
        conn.executemany("INSERT INTO daily_totals VALUES(?,?,?,?,?,?,?,?,?,?)", rows)
        conn.execute("DELETE FROM dirty_ranges WHERE end_ts<=?", (end,))
        conn.execute("UPDATE dirty_ranges SET start_ts=? WHERE start_ts<?", (end, end))
    return min(limit, (local(last-1, tz).date()-day).days+1)


def summary_intervals(conn, meta, query, now):
    if not ready(conn, query.tz):
        yield from intervals(conn, meta, 0, now)
        return
    # Screen totals need raw intervals on partially selected days. The rest can
    # be represented by one duration per source and day. Overlap-sensitive
    # metrics retain their exact union boundaries.
    partial = set()
    compare = query.start_ms, query.end_ms, now
    for edge in (*compare, *(compare_bounds(query, now) or ())):
        day = local(edge, query.tz).date()
        if edge != midnight(day, query.tz):
            partial.add(day)
    for day in partial:
        yield from intervals(conn, meta, midnight(day, query.tz),
                             min(now, midnight(day+DAY, query.tz)), live=False)
    ignored = {d.isoformat() for d in partial}
    for dev, sid, kind, day, length, a, raw in conn.execute(
            "SELECT device,source_id,kind,day,duration_ms,start_ts,segments "
            "FROM daily_totals WHERE tz=? AND start_ts<?", (query.tz, now)):
        if day in ignored:
            continue
        if raw:
            for a, b in json.loads(raw):
                yield dev, kind, sid, a, b
        else:
            yield dev, kind, sid, a, a+length
    yield from intervals(conn, meta, 0, now, only_live=True)
