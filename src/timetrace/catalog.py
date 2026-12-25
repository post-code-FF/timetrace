"""Editable classifications over immutable source identifiers."""
import json
import ntpath
import re
from collections import defaultdict

from .statistics.intervals import identify, owner, raw_sources
from .sync.storage import platform_name
from .app_names import installed_games, is_game
from .desktop_entries import find_entry, game_executable

CATEGORIES = {
    "games": ("Игры", "#9575ff", "gamepad"),
    "browsers": ("Браузеры", "#ffa75b", "globe"),
    "development": ("Разработка", "#3ccabe", "code"),
    "office": ("Офис", "#65a9ff", "file"),
    "communication": ("Общение", "#f1699a", "message"),
    "media": ("Мультимедиа", "#df9341", "play"),
    "design": ("Графика и дизайн", "#db77df", "brush"),
    "utilities": ("Утилиты", "#81b690", "wrench"),
    "system": ("Системные", "#6688a0", "settings"),
    "education": ("Образование", "#b3a051", "book"),
    "platforms": ("Игровые платформы", "#6194c4", "layers"),
    "uncategorized": ("Без категории", "#9294ab", "box"),
}
RULES = {
    "browsers": "firefox chrome chromium vivaldi brave msedge safari",
    "development": "code codium idea pycharm xcode android-studio",
    "office": "winword excel soffice libreoffice",
    "communication": "telegram discord slack teams",
    "media": "vlc mpv spotify",
    "design": "gimp inkscape blender krita",
    "platforms": "steam lutris epicgameslauncher heroic portproton bottles",
    "system": "explorer plasmashell finder",
    "utilities": "konsole wezterm alacritty",
}


def classify(resource):
    name = ntpath.basename(resource).lower().removesuffix(".exe").split(".")[-1]
    return next((k for k, names in RULES.items() if name in names.split()), "uncategorized")


def register(conn, device, resource, label, category=None):
    key = identify(device, resource)
    conn.execute("""INSERT INTO app_sources(source_id,device,resource,label,auto_category)
        VALUES(?,?,?,?,?) ON CONFLICT(source_id) DO UPDATE SET label=excluded.label,
        auto_category=excluded.auto_category,version=version+1
        WHERE label<>excluded.label OR auto_category<>excluded.auto_category""",
        (key, device, resource, label, category or classify(resource)))
    return key


def remember_local(conn, device, resource, *, ran=False):
    """Keep the last resolved identity even after a manifest or shortcut disappears."""
    from .sync.storage import SyncStore
    from .tracking.proton import is_wrapper
    if is_wrapper(resource):
        return
    key = identify(device, resource)
    existing = conn.execute("SELECT label,auto_category FROM app_sources WHERE source_id=?",
                            (key,)).fetchone()
    target = installed_games().get(resource.casefold())
    label = SyncStore.app_label(resource)
    if existing:
        fallback = {resource, ntpath.basename(resource), ntpath.basename(resource).removesuffix(".exe"),
                    resource.removeprefix("macos:"), resource.replace("steam_app_", "Steam App ")}
        if label in fallback or (resource.lower().endswith(".exe") and
                                 label == ntpath.basename(resource)[:-4]):
            label = existing[0]
    category = existing[1] if existing else classify(resource)
    if target or ran:
        category = "games"
    if existing != (label, category):
        register(conn, device, resource, label, category)
    if target:
        # Keep grouping evidence separate from explicit merge/split decisions.
        conn.execute("""INSERT INTO sync_settings VALUES(?,?) ON CONFLICT(key)
                        DO UPDATE SET value=excluded.value WHERE value<>excluded.value""",
                     ("gameAlias:" + key, target))


def remember_history(conn, device):
    played = {sid for sid, in conn.execute(
        "SELECT DISTINCT source_id FROM game_runs WHERE device=?", (device,))}
    resources = conn.execute("""SELECT DISTINCT resource_class FROM app_intervals
        UNION SELECT resource FROM app_sources WHERE device=? AND resource IS NOT NULL""",
        (device,)).fetchall()
    for resource, in resources:
        remember_local(conn, device, resource, ran=identify(device, resource) in played)


def _fields(conn):
    result = defaultdict(dict)
    for entity, field, value in conn.execute("SELECT entity,field,value FROM assignments"):
        result[entity][field] = json.loads(value)
    return result


def _set(conn, entity, field, value):
    conn.execute("INSERT OR REPLACE INTO assignments VALUES(?,?,?)",
                 (entity, field, json.dumps(value, ensure_ascii=False)))


def _categories(fields):
    result = {k: dict(id=k, name=n, color=c, icon=i) for k, (n, c, i) in CATEGORIES.items()}
    for key, fields in fields.items():
        if fields.get("definition"):
            result[key] = dict(fields["definition"], id=key)
    return result


def project(conn, meta):
    fields = _fields(conn)
    members = dict(conn.execute("SELECT source_id,app_id FROM group_members"))
    separated = {s for s, in conn.execute("SELECT source_id FROM split_sources")}
    possible = defaultdict(list)
    me = owner(conn)
    aliases = installed_games()
    saved = dict(conn.execute("SELECT substr(key,11),value FROM sync_settings WHERE key GLOB 'gameAlias:*'"))
    # Older peers send run intervals without the optional gameInfo stream.
    remote_games = set(conn.execute(
        "SELECT DISTINCT device,source_id FROM game_runs WHERE device<>?", (me,)))
    # Older hubs keyed remote apps by their public label. Only use this fallback
    # when it identifies a single source and there is no explicit source edit.
    legacy = defaultdict(list)
    for sid, row in meta.items():
        legacy[identify(row["device"], row["label"])].append(sid)
    for key, ids in legacy.items():
        if len(ids) == 1 and "category" in fields.get(key, {}):
            fields[ids[0]].setdefault("category", fields[key]["category"])
    for sid, row in meta.items():
        resource = row["resource"] or ""
        if row["category"] == "uncategorized":
            game = (row["device"], sid) in remote_games or (row["device"] == me and is_game(resource))
            row["category"] = "games" if game else classify(resource or row["label"])
        row.update({k: v for k, v in fields[sid].items() if k in ("category", "label", "tags", "review")})
        if (sid not in members and sid not in separated and (row["device"] == me or fields[sid].get("verified"))
                and re.fullmatch(r"steam_app_[0-9]+", resource)):
            possible["steam", resource].append(sid)
        elif sid not in members and sid not in separated and row["device"] == me:
            game = aliases.get(resource.casefold()) or saved.get(sid)
            if game:
                namespace = "steam" if re.fullmatch(r"steam_app_[0-9]+", game) else "game-"+me
                possible[namespace, game].append(sid)
    for (namespace, name), ids in possible.items():
        if len(ids) > 1 and not any(len({fields[s][k] for s in ids if k in fields[s]}) > 1
                                    for k in ("label", "category")):
            members.update(dict.fromkeys(ids, identify(namespace, name)))
    groups = defaultdict(list)
    for source, app in members.items():
        if source in meta:
            groups[app].append(source)
    for group, ids in groups.items():
        values = {k: next((fields[s][k] for s in ids if k in fields[s]), meta[ids[0]][k])
                  for k in ("category", "label")}
        values["tags"] = sorted({tag for sid in ids for tag in meta[sid]["tags"]})
        for sid in ids:
            meta[sid].update({k: fields[group].get(k, v) for k, v in values.items()}, id=group)
    return meta


def catalog(conn):
    from .statistics.intervals import sources
    meta = sources(conn)
    rows = {}
    for sid, item in meta.items():
        row = rows.setdefault(item["id"], {k: v for k, v in item.items() if k != "resource"})
        row.setdefault("sources", []).append(sid)
        if item["device"] not in row.setdefault("devices", []):
            row["devices"].append(item["device"])
    devices = [dict(id=owner(conn), name="Этот компьютер", os=platform_name())]
    devices.extend(dict(id=d, name=n, os=o) for d, n, o in conn.execute("SELECT id,name,os FROM sync_devices"))
    categories = [dict(c, system=c["id"] in CATEGORIES) for c in _categories(_fields(conn)).values()]
    return dict(apps=list(rows.values()), categories=categories,
                devices=devices, tags=sorted({tag for r in rows.values() for tag in r["tags"]}))


def game_candidates(conn, *, observed=None):
    """Probe installed games without populating the catalog with unplayed titles.

    During a sample the writer registers only confirmed processes. An existing
    window identity takes precedence over the desktop file's suggested identity.
    """
    me = owner(conn)
    local = {item["resource"].casefold(): (sid, item["category"])
             for sid, item in project(conn, raw_sources(conn)).items()
             if item["device"] == me and item["resource"]}
    result = {key: sid for key, (sid, category) in local.items() if category == "games"}
    aliases_by_name = installed_games()
    for key, sid in list(result.items()):
        if key not in aliases_by_name and (entry := find_entry(key)):
            if exe := game_executable(entry.values.get("Exec", "")):
                result.setdefault(exe, sid)
    groups = defaultdict(list)
    for alias, resource in aliases_by_name.items():
        groups[resource].append(alias)
    for resource, aliases in groups.items():
        existing = next((local[a] for a in aliases if a in local), None)
        if existing:
            sid, category = existing
            if category != "games":
                continue
        else:
            sid = identify(me, resource)
            if observed is not None:
                if sid not in observed:
                    continue
                remember_local(conn, me, resource, ran=True)
        for alias in aliases:
            result[alias] = sid
    return result


def refine(conn, device, seq, source_id, label):
    """Attach proof for one historical row without duplicating its time."""
    row = conn.execute("SELECT label,start_ts,end_ts FROM sync_history "
                       "WHERE device=? AND kind='a' AND id=?", (device, seq)).fetchone()
    if not row:
        raise ValueError("Нет исходной записи")
    # The source ID is stable even when a launcher starts reporting a better name.
    # Explicit names and categories live in assignments and still take precedence.
    conn.execute("""INSERT INTO app_sources(source_id,device,label) VALUES(?,?,?)
        ON CONFLICT(source_id) DO UPDATE SET label=excluded.label,version=version+1
        WHERE device=excluded.device AND label<>excluded.label""", (source_id, device, label))
    if conn.execute("SELECT device FROM app_sources WHERE source_id=?", (source_id,)).fetchone()[0] != device:
        raise ValueError("Неверное устройство")
    if not conn.execute("INSERT OR IGNORE INTO interval_sources(device,kind,id,source_id) "
                        "VALUES(?,'a',?,?)", (device, seq, source_id)).rowcount:
        return
    fields = _fields(conn)
    old = fields[identify(device, row[0])]
    for key in ("category", "label", "tags"):
        if key in old and key not in fields[source_id]:
            _set(conn, source_id, key, old[key])
            _set(conn, source_id, "review", True)
    from .migrations import mark_dirty
    mark_dirty(conn, device, *row[1:])


def preview_merge(conn, value, game_mode, now):
    from .statistics.intervals import duration, intervals

    ids, category = value["sources"], value["category"]
    meta = project(conn, raw_sources(conn))
    if (set(value) != {"sources", "category"} or not isinstance(ids, list)
            or not 2 <= len(ids) <= 128 or len(set(ids)) != len(ids)
            or any(meta[sid]["id"] != sid for sid in ids)):
        raise ValueError("Выберите отдельные приложения")
    _validate("category", category, _categories(_fields(conn)))
    selected = set(ids)
    runtime = game_mode == "runtime" and category == "games"
    spans, observed = defaultdict(list), set()
    for device, kind, sid, a, b in intervals(conn, meta, 0, now, include_presence=False):
        if sid in selected:
            if kind == "coverage":
                observed.add(sid)
            elif kind == ("run" if runtime else "a"):
                spans[device].append((a, b))
    return dict(lifetimeMs=None if runtime and not observed else sum(map(duration, spans.values())),
                partial=runtime and observed != selected)


def preview_split(conn, group_id):
    raw = raw_sources(conn)
    fields = _fields(conn)
    meta = project(conn, {k: dict(v) for k, v in raw.items()})
    for item in raw.values():
        if item["category"] == "uncategorized" and item["resource"]:
            resource = item["resource"]
            item["category"] = ("games" if item["device"] == owner(conn) and is_game(resource)
                                else classify(resource))
    original = [dict(id=sid, device=item["device"], **{k: fields[sid].get(k, raw[sid][k]) for k in ("label", "category", "tags")})
                for sid, item in meta.items() if item["id"] == group_id]
    if len(original) < 2:
        raise ValueError("Группа уже изменилась")
    return dict(sources=original, group=next(a for a in catalog(conn)["apps"] if a["id"] == group_id))


def _validate(field, value, categories):
    if field == "category":
        if not isinstance(value, str) or value not in categories:
            raise ValueError("Неизвестная категория")
    elif field == "tags":
        if not isinstance(value, list) or not all(isinstance(t, str) and 0 < len(t.strip()) <= 80 for t in value):
            raise ValueError("Недопустимый тег")
        return sorted({t.strip() for t in value})
    elif field == "label":
        if not isinstance(value, str) or not 0 < len(value.strip()) <= 256:
            raise ValueError("Недопустимое имя")
        return value.strip()
    else:
        raise ValueError("Неизвестное поле")
    return value


def _apply(conn, entity, field, value):
    fields = _fields(conn)
    categories = _categories(fields)
    if field == "definition":
        if value is None:
            if entity in CATEGORIES:
                raise ValueError("Системная категория")
            for key, attrs in fields.items():
                if attrs.get("category") == entity:
                    _set(conn, key, "category", "uncategorized")
        elif (not isinstance(value, dict) or set(value) != {"name", "color", "icon"}
              or not all(isinstance(v, str) and 0 < len(v.strip()) <= 80 for v in value.values())
              or not re.fullmatch(r"#[\da-fA-F]{6}", value["color"])):
            raise ValueError("Проверьте название, цвет и значок")
        _set(conn, entity, field, value)
    elif field == "merge":
        ids = value["sources"]
        meta = project(conn, raw_sources(conn))
        if (len(set(ids)) < 2 or entity in meta or not set(ids) <= meta.keys()
                or any(item["id"] == entity for item in meta.values())
                or any(meta[s]["id"] != s for s in ids)):
            raise ValueError("Выберите разные источники и новую группу")
        for key in ("label", "category", "tags"):
            if key in value:
                _set(conn, entity, key, _validate(key, value[key], categories))
            elif key != "tags" and len({fields[s][key] for s in ids if key in fields[s]}) > 1:
                raise ValueError("Выберите общее значение")
        conn.executemany("INSERT OR REPLACE INTO group_members VALUES(?,?)", [(s, entity) for s in ids])
    elif field == "split":
        preview = preview_split(conn, entity)
        available = {s["id"] for s in preview["sources"]}
        selected = set(value.get("sources", available))
        mode = value["mode"]
        if not selected or not selected <= available or mode not in ("restore", "inherit", "custom"):
            raise ValueError("Недопустимое разделение")
        detached = available if len(available-selected) <= 1 else selected
        for sid in detached:
            attrs = ({} if mode == "restore" or sid not in selected else preview["group"] if mode == "inherit"
                     else value["custom"][sid])
            for key in ("label", "category", "tags"):
                if key in attrs:
                    _set(conn, sid, key, _validate(key, attrs[key], categories))
            conn.execute("DELETE FROM group_members WHERE source_id=?", (sid,))
            conn.execute("INSERT OR IGNORE INTO split_sources VALUES(?)", (sid,))
        if detached == available:
            conn.execute("DELETE FROM assignments WHERE entity=? AND field IN ('label','category','tags')",
                         (entity,))
    else:
        _set(conn, entity, field, _validate(field, value, categories))


def edit(conn, change):
    entity = change["entity"]
    if not isinstance(entity, str) or not 0 < len(entity) <= 128:
        raise ValueError("Неверный идентификатор")
    conn.execute("SAVEPOINT edit_catalog")
    try:
        _apply(conn, entity, change["field"], change["value"])
    except Exception:
        conn.execute("ROLLBACK TO edit_catalog")
        raise
    finally:
        conn.execute("RELEASE edit_catalog")
    return dict(entity=entity, field=change["field"])
