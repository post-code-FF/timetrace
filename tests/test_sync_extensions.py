import json
from contextlib import closing
from pathlib import Path

import pytest

from timetrace.catalog import catalog, identify
from timetrace.db import Store
from timetrace.sync.changes import apply_operation, resolve, local_edit, conflicts
from timetrace.sync.extensions import (
    FEATURES, negotiate, preview_transfer, transfer, outgoing, accept, cursors,
)
from timetrace.sync.protocol import Frames
from timetrace.sync.storage import SyncStore

DATA = json.loads(Path("contracts/fixtures/sync.json").read_text())


def test_v1_matrix():
    assert negotiate(FEATURES, None) == negotiate([], FEATURES) == set()
    assert negotiate(FEATURES, DATA["features"]) == set(DATA["features"])


@pytest.fixture
def db(tmp_path):
    with closing(Store(tmp_path/"local.db")) as store:
        store.open_app_interval("editor", "PRIVATE", 0)
        store.close_open_app_interval(1200)
        yield store._conn


def op(device, field, value, entity, seq=1, base=None):
    return dict(opId=f"{device}:{seq}", origin=device, seq=seq, entity=entity, field=field,
                value=value, base=base or [], created=100)


def test_conflict_merge(db):
    sid = catalog(db)["apps"][0]["id"]
    for field, a, b, seq in [("tags", ["x"], ["y"], 1), ("category", "office", "games", 2)]:
        for device, value in (("a"*32, a), ("b"*32, b)):
            change = op(device, field, value, sid, seq)
            apply_operation(db, "hub", change)
            apply_operation(db, "hub", change)
    assert catalog(db)["apps"][0]["tags"] == ["x", "y"]
    assert catalog(db)["apps"][0]["category"] == "uncategorized"
    conflict, = conflicts(db)
    resolve(db, conflict["id"], "games")
    assert not conflicts(db)
    assert catalog(db)["apps"][0]["category"] == "games"


def test_replay(db, tmp_path):
    owner = db.execute("SELECT value FROM sync_settings WHERE key='id'").fetchone()[0]
    sid = identify(owner, "editor")
    local_edit(db, "hub", dict(entity=sid, field="category", value="games"))
    db.execute("INSERT INTO game_runs VALUES(?,1,?,0,NULL,2000,1)", (owner, sid))
    target = SyncStore(tmp_path/"peer.db")
    target.apply_batch(owner, "a", [[1,0,1200,"Editor"]])
    with target._connect() as dest:
        packets = list(outgoing(db, "hub", {}, FEATURES))
        assert "PRIVATE" not in json.dumps(packets)
        for packet in packets*2:
            accept(dest, "hub", packet, owner)
        assert not list(outgoing(db, "hub", cursors(dest, "hub"), FEATURES))
        db.execute("UPDATE game_runs SET end_ts=2400,version=2")
        for packet in outgoing(db, "hub", cursors(dest, "hub"), FEATURES):
            accept(dest, "hub", packet, owner)
        assert dest.execute("SELECT end_ts FROM game_runs").fetchall() == [(2400,)]
        assert dest.execute("SELECT count(*) FROM interval_sources").fetchone()[0] == 1


def test_hub_switch(db):
    foreign = "a"*32
    db.execute("INSERT INTO sync_devices VALUES(?,'A','Linux',100,'{}',NULL,'old')", (foreign,))
    db.execute("INSERT INTO sync_history VALUES(?,'p',1,1,100,'active')", (foreign,))
    apply_operation(db, "old", op(foreign, "label", "Old value", "remote"))
    assert foreign not in json.dumps(list(outgoing(db, "new", {}, FEATURES)))
    preview = preview_transfer(db, "old", "new")
    db.execute("INSERT INTO sync_history VALUES(?,'p',2,100,200,'idle')", (foreign,))
    with pytest.raises(ValueError):
        transfer(db, preview["id"])
    fresh = preview_transfer(db, "old", "new")
    assert transfer(db, fresh["id"])["devices"] == [foreign]
    with pytest.raises(ValueError):
        transfer(db, fresh["id"])


def test_limits():
    with pytest.raises(ValueError):
        Frames(None).send({"large":"x"*DATA["frameLimit"]})


def test_negotiated_exchange(tmp_path, monkeypatch):
    from timetrace.sync import network
    hub_store = SyncStore(tmp_path/"hub.db")
    store = SyncStore(tmp_path/"client.db")
    with closing(network.Hub(hub_store, 0, host="127.0.0.1")) as hub, closing(network.DesktopSync(store)) as client:
        monkeypatch.setattr(network, "PORT", hub.port)
        client._pair(hub.invite(), "127.0.0.1")
        link = json.loads(store.setting("link"))
        sid = identify(store.local.id, "game.exe")
        with store._connect() as db:
            db.execute("INSERT INTO app_intervals VALUES (1,'game.exe','PRIVATE',100,200)")
            db.execute("INSERT INTO game_runs VALUES(?,1,?,100,500,500,1)", (store.local.id,sid))
            local_edit(db, hub.digest, dict(entity=sid, field="category", value="games"))
        client._sync(link)
        with hub_store._connect() as db:
            assert db.execute("SELECT start_ts,end_ts FROM game_runs").fetchall() == [(100,500)]
            assert next(a for a in catalog(db)["apps"] if a["id"]==sid)["category"] == "games"
            local_edit(db, hub.digest, dict(entity=sid, field="label", value="Game"))
        client._sync(link)
        with store._connect() as db:
            assert catalog(db)["apps"][0]["label"] == "Game"


def test_confirmed_archive_only(db, tmp_path):
    former = "d"*32
    db.execute("INSERT INTO sync_devices VALUES(?,'Old','Windows',100,'{}',NULL,'old')",(former,))
    db.execute("INSERT INTO sync_history VALUES(?,'p',1,5,50,'active')", (former,))
    preview = preview_transfer(db,"old","new")
    transfer(db,preview["id"])
    db.execute("INSERT INTO sync_history VALUES(?,'p',2,50,80,'idle')", (former,))
    packets = [p for p in outgoing(db,"new",{},FEATURES) if p["owner"] == former]
    target = SyncStore(tmp_path/"hub.db")
    sender = db.execute("SELECT value FROM sync_settings WHERE key='id'").fetchone()[0]
    with target._connect() as dest:
        for packet in packets*2:
            accept(dest,"new",packet,sender)
        assert dest.execute("SELECT device,id FROM sync_history").fetchall() == [(former,1)]


def test_replay_conflict_resolution(db):
    sid = catalog(db)["apps"][0]["id"]
    common = op("a"*32, "label", "common", sid)
    apply_operation(db, "hub", common)
    for device in ("b"*32, "c"*32):
        apply_operation(db,"hub",op(device,"label",device,sid,base=[common["opId"]]))
    assert catalog(db)["apps"][0]["label"] == "common"
    conflict, = conflicts(db)
    resolve(db, conflict["id"], "resolved")
    assert catalog(db)["apps"][0]["label"] == "resolved"
    with pytest.raises(ValueError):
        apply_operation(db, "hub", {**common, "value":"replace"})


def test_refuse_forged_source(db):
    with pytest.raises(ValueError):
        accept(db, "hub", dict(owner="d"*32,stream="runs",cursor=1,
                               rows=[[1,"e"*64,0,10,10,1]]), "b"*32)


def test_label_category_reaches_owner_even_after_source_was_refined(db):
    from timetrace.statistics.intervals import owner
    from timetrace.catalog import register
    sid = register(db, owner(db), "editor", "Text Studio")
    legacy = identify(owner(db), "Text Studio")
    apply_operation(db, "hub", op("a"*32, "category", "office", legacy))
    assert catalog(db)["apps"][0]["category"] == "office"
    local_edit(db, "hub", dict(entity=sid, field="category", value="development"))
    assert catalog(db)["apps"][0]["category"] == "development"


def test_relay_preserves_order_across_authors_and_custom_categories(db, tmp_path):
    author, editor = "f"*32, "a"*32
    for device in (author, editor):
        db.execute("INSERT INTO sync_devices VALUES(?,'A','Linux',100,'{}','token','hub')", (device,))
    apply_operation(db, "hub", op(author, "definition", dict(name="Music", color="#abcd12", icon="music"), "music"))
    apply_operation(db, "hub", op(author, "category", "office", "demo", 2))
    apply_operation(db, "hub", op(editor, "category", "music", "demo", 1, [author+":2"]))
    with SyncStore(tmp_path/"client.db")._connect() as dest:
        for packet in outgoing(db, "hub", {}, {"changes"}, relay=True):
            accept(dest, "hub", packet)
        assert json.loads(dest.execute("SELECT value FROM assignments WHERE entity='demo'").fetchone()[0]) == "music"


def test_categories_edited_before_pairing_and_remote_bulk_edit(tmp_path, monkeypatch):
    from timetrace.sync import network
    hub_store = SyncStore(tmp_path/"host.db")
    store = SyncStore(tmp_path/"client.db")
    with store._connect() as db:
        db.execute("INSERT INTO app_intervals VALUES (1,'editor',NULL,100,200)")
        sid = identify(store.local.id, 'editor')
        local_edit(db, store.local.id, dict(entity='work',field='definition',
                   value=dict(name='Work',color='#abc123',icon='work')))
        local_edit(db, store.local.id, dict(entity=sid,field='category',value='work'))
    with closing(network.Hub(hub_store, 0, host="127.0.0.1")) as hub, closing(network.DesktopSync(store)) as client:
        monkeypatch.setattr(network, "PORT", hub.port)
        client._pair(hub.invite(), "127.0.0.1")
        link = json.loads(store.setting("link"))
        client._sync(link)
        with hub_store._connect() as db:
            assert catalog(db)["apps"][0]["category"] == "work"
            local_edit(db, hub.digest, dict(entity=sid, field='category', value='office'))
        client._sync(link)
        with store._connect() as db:
            assert catalog(db)["apps"][0]["category"] == "office"


def test_game_with_no_window_reaches_remote_library(tmp_path):
    from timetrace.catalog import register
    source = SyncStore(tmp_path/"game.db")
    peer = SyncStore(tmp_path/"peer.db")
    with source._connect() as db, peer._connect() as dest:
        device = source.local.id
        sid = register(db, device, 'private-folder/racer.exe', 'Racer', 'games')
        db.execute("INSERT INTO game_runs VALUES(?,1,?,10,100,100,1)", (device, sid))
        packets = list(outgoing(db, "hub", {}, FEATURES))
        assert 'private-folder' not in json.dumps(packets)
        for packet in packets:
            accept(dest, "hub", packet)
        row, = catalog(dest)["apps"]
        assert (row["label"], row["category"]) == ("Racer", "games")


def test_three_desktops_bulk_edit_round_trip(tmp_path, monkeypatch):
    from contextlib import ExitStack
    from timetrace.service import Core
    from timetrace.sync import network

    def request(core, method, **params):
        reply = core.dispatch(dict(id=1, v=1, method=method, params=params))
        assert "error" not in reply, reply
        return reply["result"]

    with ExitStack() as stack:
        a, b, host = [stack.enter_context(Core(tmp_path/name, headless=True))
                      for name in ("a.db", "b.db", "host.db")]
        hub = stack.enter_context(closing(network.Hub(host.replica, 0, host="127.0.0.1")))
        monkeypatch.setattr(network, "PORT", hub.port)
        for core, resource in zip((a, b, host), ("editor", "browser", "tool")):
            core.store.open_app_interval(resource, None, 1000)
            core.store.close_open_app_interval(1300)

        def connect(core):
            client = stack.enter_context(closing(network.DesktopSync(core.replica)))
            client._pair(hub.invite(), "127.0.0.1")
            return lambda: client._sync(json.loads(core.replica.setting("link")))

        sync_a, sync_b = connect(a), connect(b)
        sync_b()
        sync_a()
        ids = [row["id"] for row in request(a, "catalog")["apps"]]
        assert len(ids) == 3
        request(a, "edit", entity="project", field="definition",
                value={"name":"Проект", "icon":"work", "color":"#abcd12"})
        for origin, category, send, receive in ((a, "project", sync_a, sync_b), (b, "games", sync_b, sync_a)):
            request(origin, "edit", apps=ids, category=category)
            send()
            receive()
            for core in (a, b, host):
                apps = request(core, "catalog")["apps"]
                assert {r["id"]:r["category"] for r in apps} == dict.fromkeys(ids, category)
                assert not request(core, "conflicts")
