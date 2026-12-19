"""Per-hub causal metadata log. A device clock is only a display hint."""
import json
import time
from hashlib import sha256

from timetrace.catalog import edit
from timetrace.statistics.intervals import owner
from .storage import valid_id, valid_number


def _heads(conn, hub, entity, field):
    return [json.loads(body) for body, in conn.execute(
        "SELECT body FROM heads JOIN change_log USING(hub,entity,field,op_id) "
        "WHERE hub=? AND entity=? AND field=? ORDER BY op_id", (hub, entity, field))]


def local_edit(conn, hub_id, change):
    origin = owner(conn)
    entity, field = change["entity"], change["field"]
    current = _heads(conn, hub_id, entity, field)
    seq = conn.execute("SELECT coalesce(max(revision),0)+1 FROM change_log").fetchone()[0]
    op = dict(opId=f"{origin}:{seq}", origin=origin, seq=seq, entity=entity, field=field,
              value=change["value"], base=[o["opId"] for o in current],
              created=time.time_ns()//1_000_000)
    return apply_operation(conn, hub_id, op)


def _write(conn, entity, field, value):
    if field == "gapMinutes":
        if type(value) is not int or not 0 <= value <= 525600:
            raise ValueError("Недопустимый интервал")
        conn.execute("INSERT OR REPLACE INTO sync_settings VALUES('gapMinutes',?)", (str(value),))
    else:
        edit(conn, dict(entity=entity, field=field, value=value))


def _known(conn, hub, op):
    seen, work = {}, list(op["base"])
    while work:
        key = work.pop()
        if key in seen:
            continue
        row = conn.execute("SELECT body FROM change_log WHERE hub=? AND op_id=? AND entity=? AND field=?",
                           (hub, key, op["entity"], op["field"])).fetchone()
        if not row:
            raise ValueError("Не получена предыдущая версия")
        seen[key] = json.loads(row[0])
        work.extend(seen[key]["base"])
    return seen


def apply_operation(conn, hub_id, op):
    if not (isinstance(op, dict) and valid_id(op.get("origin")) and valid_number(op.get("seq"))
            and op["seq"] > 0 and op.get("opId") == f'{op["origin"]}:{op["seq"]}'
            and isinstance(op.get("entity"), str) and 0 < len(op["entity"]) <= 128
            and op.get("field") in ("category","label","tags","definition","merge","split","gapMinutes")
            and isinstance(op.get("base"), list) and len(op["base"]) <= 128
            and all(isinstance(k, str) for k in op["base"]) and "value" in op
            and valid_number(op.get("created", 0))):
        raise ValueError("Некорректная операция")
    body = json.dumps(op, sort_keys=True, ensure_ascii=False)
    if len(body.encode()) > 65536:
        raise ValueError("Слишком большая операция")
    existing = conn.execute("SELECT body FROM change_log WHERE hub=? AND op_id=?",
                            (hub_id, op["opId"])).fetchone()
    if existing:
        if existing[0] != body:
            raise ValueError("Повторный номер операции")
        return {"opId":op["opId"], "replayed":True}
    key = hub_id, op["entity"], op["field"]
    conn.execute("SAVEPOINT apply_change")
    try:
        prior = _heads(conn, *key)
        if op["base"]:
            _known(conn, hub_id, op)
        conn.execute("INSERT INTO change_log(hub,op_id,origin,entity,field,body) VALUES(?,?,?,?,?,?)",
                     (hub_id,op["opId"],op["origin"],*key[1:],body))
        conn.executemany("DELETE FROM heads WHERE hub=? AND entity=? AND field=? AND op_id=?",
                         [(*key, parent) for parent in op["base"]])
        conn.execute("INSERT INTO heads VALUES(?,?,?,?)", (*key, op["opId"]))
        heads = _heads(conn, *key)
        conn.execute("DELETE FROM conflicts WHERE hub=? AND entity=? AND field=?", key)
        value = op["value"]
        conflict = None
        if len(heads) > 1 and not all(h["value"] == value for h in heads):
            ancestors = [_known(conn, hub_id, h) for h in heads]
            common = set.intersection(*(set(a) for a in ancestors))
            old = next((json.loads(r[1]) for r in conn.execute(
                "SELECT op_id,body FROM change_log WHERE hub=? AND entity=? AND field=? ORDER BY revision DESC",
                key) if r[0] in common), None)
            if op["field"] == "tags":
                before = set(old["value"]) if old else set()
                sets = [set(h["value"]) for h in heads]
                value = sorted((set.union(*sets)-before) | set.intersection(*sets))
            else:
                conflict = sha256(json.dumps([key, [h["opId"] for h in heads]]).encode()).hexdigest()
                conn.execute("INSERT INTO conflicts VALUES(?,?,?,?,?)",
                             (conflict,*key,json.dumps(heads)))
                value = old["value"] if old else None
                if old is None:
                    conn.execute("DELETE FROM assignments WHERE entity=? AND field=?", key[1:])
        if not conflict or value is not None:
            _write(conn, *key[1:], value)
        return {"opId":op["opId"], "conflict":conflict}
    except Exception:
        conn.execute("ROLLBACK TO apply_change")
        raise
    finally:
        conn.execute("RELEASE apply_change")


def conflicts(conn):
    return [dict(id=i, entity=e, field=f, variants=json.loads(b))
            for i,e,f,b in conn.execute("SELECT id,entity,field,body FROM conflicts")]


def resolve(conn, conflict_id, value):
    row = conn.execute("SELECT hub,entity,field FROM conflicts WHERE id=?", (conflict_id,)).fetchone()
    if not row:
        raise ValueError("Конфликт уже разрешён")
    return local_edit(conn, row[0], dict(entity=row[1], field=row[2], value=value))

def publish_offline_categories(conn, hub):
    """Send local metadata edited before pairing, without forwarding another hub's history."""
    from timetrace.statistics.intervals import raw_sources
    me = owner(conn)
    local = {sid for sid, item in raw_sources(conn).items() if item["device"] == me}
    for entity, field, raw in conn.execute("""
        SELECT a.entity,a.field,a.value FROM assignments a
        JOIN heads h USING(entity,field) JOIN change_log c USING(hub,entity,field,op_id)
        WHERE h.hub=? AND c.origin=? AND a.field IN ('category','definition','label','tags')
        AND NOT EXISTS (SELECT 1 FROM heads x WHERE x.hub=? AND x.entity=a.entity AND x.field=a.field)
        ORDER BY a.field DESC""", (me, me, hub)).fetchall():
        value = json.loads(raw)
        if value is not None and (field == "definition" or entity in local):
            local_edit(conn, hub, dict(entity=entity, field=field, value=value))
