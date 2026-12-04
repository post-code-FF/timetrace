import sqlite3
from datetime import datetime, timezone

from timetrace.db import Store
from timetrace.sync.storage import SyncStore
from timetrace.ui.main_window import MainWindow


def test_sync_preserves_existing_history_and_merges_current_interval(tmp_path):
    path = tmp_path / "source.db"
    tracking = Store(path)
    tracking.open_presence_interval("active", 1000)
    tracking.close_open_presence_interval(5000)
    tracking.open_presence_interval("idle", 5000)
    tracking.open_app_interval("firefox", "Private page title", 1000)
    tracking.close_open_app_interval(5000)
    tracking.checkpoint(9000)

    source = SyncStore(path, name="desktop", os_name="Arch Linux")
    target = SyncStore(tmp_path / "target.db", name="desktop", os_name="Windows 11")
    target.save_device(source.device_status())
    for batch in source.local_batches({"p": 0, "a": 0}):
        target.apply_batch(source.local.id, **batch)
        target.apply_batch(source.local.id, **batch)
    assert [(r.state, r.start_ts, r.end_ts) for r in target.presence(
        source.local.id, 0, 100000
    )] == [("active", 1000, 5000), ("idle", 5000, 9000)]
    assert target.apps(source.local.id, 0, 100000)[0].window_title is None

    tracking.close_open_presence_interval(9500)
    tracking.open_presence_interval("active", 9500)
    tracking.checkpoint(11000)
    target.save_device(source.device_status())
    for batch in source.local_batches(target.cursors()[source.local.id]):
        target.apply_batch(source.local.id, **batch)
    assert [(r.start_ts, r.end_ts) for r in target.presence(
        source.local.id, 0, 100000
    )] == [(1000, 5000), (5000, 9500), (9500, 11000)]
    assert SyncStore(path).local.id == source.local.id
    tracking.close()



def test_legacy_backwards_interval_does_not_block_sync(tmp_path):
    path = tmp_path / "source.db"
    tracker = Store(path)
    tracker.close()
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO app_intervals VALUES (1, 'firefox', NULL, 4000, 3000)")
        db.execute("INSERT INTO app_intervals VALUES (2, 'firefox', NULL, 5000, 7000)")

    source = SyncStore(path, name="source", os_name="Arch Linux")
    target = SyncStore(tmp_path / "target.db")
    target.save_device(source.device_status())
    for batch in source.local_batches({}):
        target.apply_batch(source.local.id, **batch)

    assert target.cursors()[source.local.id] == {"a": 2}
    assert [(row.start_ts, row.end_ts) for row in target.apps(source.local.id, 0, 8000)] == [
        (5000, 7000),
    ]
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT end_ts FROM app_intervals WHERE id=1").fetchone() == (3000,)


def test_device_buttons_and_total(qtbot, tmp_path):
    path = tmp_path / "tracking.db"
    local = Store(path)
    local_sync = SyncStore(path, name="desktop", os_name="Arch Linux")
    remote = SyncStore(tmp_path / "remote.db", name="desktop", os_name="Windows 11")
    now = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
    start = int(now.timestamp() * 1000) - 100_000
    local.open_presence_interval("active", start)
    local.close_open_presence_interval(start + 60_000)
    local_sync.save_device({"id": remote.local.id, "name": remote.local.name,
                            "os": remote.local.os_name, "observed": 0, "live": {}})
    local_sync.apply_batch(remote.local.id, "p", [[1, start, start + 30_000, "active"]])

    window = MainWindow(local, timezone.utc, lambda: now, sync_store=local_sync)
    qtbot.addWidget(window)
    assert window.app_list._total_label.text() == "Всего: 0:01:00"
    window._device_buttons[remote.local.id].click()
    assert window.app_list._total_label.text() == "Всего: 0:00:30"
    window._device_buttons["all"].click()
    assert window.app_list._total_label.text() == "Всего: 0:01:30"
    assert len(window._remote_tracks) == 1
    local.close()


def test_desktop_hub_catches_up_two_os_after_restart(monkeypatch, tmp_path):
    import json
    from contextlib import ExitStack, closing

    import pytest
    from timetrace.sync import network

    with ExitStack() as cleanup:
        def make_installation(name, os_name):
            path = tmp_path / (name + ".db")
            tracking = cleanup.enter_context(closing(Store(path)))
            sync = SyncStore(path, name="same-host" if name != "hub" else "laptop", os_name=os_name)
            service = cleanup.enter_context(closing(network.DesktopSync(sync)))
            return tracking, sync, service

        _, hub_store, _ = make_installation("hub", "Ubuntu")
        arch, arch_store, arch_client = make_installation("arch", "Arch Linux")
        win, win_store, win_client = make_installation("win", "Windows 11")
        with closing(network.Hub(hub_store, 0, host="127.0.0.1")) as hub:
            monkeypatch.setattr(network, "PORT", hub.port)
            code = hub.invite()
            with pytest.raises(ValueError, match="Код не принят"):
                arch_client._pair(code[:-1] + str((int(code[-1]) + 1) % 10), "127.0.0.1")
            arch_client._pair(code, "127.0.0.1")
            with pytest.raises(ValueError, match="Код не принят"):
                win_client._pair(code, "127.0.0.1")
            win_client._pair(hub.invite(), "127.0.0.1")
            arch_client._sync(json.loads(arch_store.setting("link")))
            win_client._sync(json.loads(win_store.setting("link")))
            old_digest = hub.digest
            port = hub.port

        # The hub is off while both installations record data.
        for local in (arch, win):
            local.open_presence_interval("active", 1000)
            local.close_open_presence_interval(5000)

        with closing(network.Hub(hub_store, port, host="127.0.0.1")) as hub:
            assert hub.digest == old_digest
            arch_client._sync(json.loads(arch_store.setting("link")))
            win_client._sync(json.loads(win_store.setting("link")))
            arch_client._sync(json.loads(arch_store.setting("link")))
            arch_client._sync(json.loads(arch_store.setting("link")))
            assert len(arch_store.presence(win_store.local.id, 0, 100000)) == 1
            assert len(win_store.presence(arch_store.local.id, 0, 100000)) == 1
            assert {d.os_name for d in hub_store.devices()} == {"Windows 11", "Arch Linux"}


def test_client_rediscovers_hub_when_old_address_gets_another_certificate(monkeypatch, tmp_path):
    import json
    from contextlib import ExitStack, closing

    from timetrace.sync import network

    with ExitStack() as cleanup:
        def make_store(name):
            path = tmp_path / (name + ".db")
            cleanup.enter_context(closing(Store(path)))
            return SyncStore(path, name=name)

        client_store = make_store("client")
        expected = cleanup.enter_context(closing(
            network.Hub(make_store("expected"), 0, host="127.0.0.1")
        ))
        other = cleanup.enter_context(closing(
            network.Hub(make_store("other"), 0, host="127.0.0.1")
        ))
        client = cleanup.enter_context(closing(network.DesktopSync(client_store)))
        monkeypatch.setattr(network, "PORT", expected.port)
        client._pair(expected.invite(), "127.0.0.1")

        link = json.loads(client_store.setting("link"))
        link["address"][1] = other.port
        client_store.set_setting("link", json.dumps(link))
        monkeypatch.setattr(network, "discover",
                            lambda digest, port, exact: [("127.0.0.1", expected.port)])
        client._sync(link)
        assert json.loads(client_store.setting("link"))["address"] == ["127.0.0.1", expected.port]
        assert [d.name for d in client_store.devices()] == ["expected"]


def test_remote_icon_arrives_after_application_history(qtbot, tmp_path):
    import base64

    from timetrace.app_list_widget import AppListWidget

    path = tmp_path / "source.db"
    tracker = Store(path)
    source = SyncStore(path, name="Test desktop", os_name="Windows 11")
    target = SyncStore(tmp_path / "target.db")
    tracker.close()
    target.save_device(source.device_status())
    target.apply_batch(source.local.id, "a", [[1, 1000, 3000, "Editor"]])

    widget = AppListWidget()
    qtbot.addWidget(widget)
    pixels = bytes((214, 27, 38, 255)) * (24 * 24)
    source.save_local_icons({"Editor": base64.b64encode(pixels).decode("ascii")})
    target.save_device(source.device_status())

    widget.set_intervals(target.apps(source.local.id, 0, 4000))
    image = widget._table.item(0, 0).icon().pixmap(24, 24).toImage()
    assert image.pixelColor(12, 12).getRgb() == (214, 27, 38, 255)


def test_backfill_reaches_recent_applications_in_one_scheduled_sync(monkeypatch, tmp_path):
    import json
    from contextlib import ExitStack, closing

    from timetrace.sync import network, storage

    monkeypatch.setattr(network, "BATCH_SIZE", 2, raising=False)
    monkeypatch.setattr(storage, "BATCH_SIZE", 2)
    monkeypatch.setattr(network, "BATCHES_PER_STREAM", 2)
    monkeypatch.setattr(storage, "BATCHES_PER_STREAM", 2)

    with ExitStack() as cleanup:
        def make_installation(name, os_name):
            path = tmp_path / (name + ".db")
            tracking = cleanup.enter_context(closing(Store(path)))
            return tracking, SyncStore(path, name=name, os_name=os_name)

        arch, arch_store = make_installation("arch", "Arch Linux")
        _, win_store = make_installation("windows", "Windows 11")
        for start in range(1000, 6000, 1000):
            arch.open_app_interval("firefox", None, start)
            arch.close_open_app_interval(start + 500)
        hub = cleanup.enter_context(closing(network.Hub(arch_store, 0, host="127.0.0.1")))
        client = cleanup.enter_context(closing(network.DesktopSync(win_store)))
        monkeypatch.setattr(network, "PORT", hub.port)
        client._pair(hub.invite(), "127.0.0.1")
        client._sync(json.loads(win_store.setting("link")))
        assert [row.start_ts for row in win_store.apps(arch_store.local.id, 4500, 6500)] == [5000]


def test_rejected_upload_still_receives_other_device_history(monkeypatch, tmp_path):
    import json
    from contextlib import ExitStack, closing

    from timetrace.sync import network

    with ExitStack() as cleanup:
        hub_path = tmp_path / "arch.db"
        win_path = tmp_path / "windows.db"
        arch = cleanup.enter_context(closing(Store(hub_path)))
        cleanup.enter_context(closing(Store(win_path)))
        arch_store = SyncStore(hub_path, name="Arch PC", os_name="Arch Linux")
        win_store = SyncStore(win_path, name="Windows PC", os_name="Windows 11")
        arch.open_app_interval("firefox", None, 1000)
        arch.close_open_app_interval(3000)
        hub = cleanup.enter_context(closing(network.Hub(arch_store, 0, host="127.0.0.1")))
        client = cleanup.enter_context(closing(network.DesktopSync(win_store)))
        monkeypatch.setattr(network, "PORT", hub.port)
        client._pair(hub.invite(), "127.0.0.1")
        monkeypatch.setattr(win_store, "local_batches", lambda cursors: iter([
            {"kind": "a", "rows": [[1, 2000, 1000, "Invalid source interval"]]},
        ]))
        client._sync(json.loads(win_store.setting("link")))
        assert [row.display_label for row in win_store.apps(arch_store.local.id, 0, 4000)]
        assert arch_store.cursors() == {}


def test_collector_exports_local_icon(qtbot, monkeypatch, tmp_path):
    import base64

    from PySide6.QtGui import QColor, QIcon, QPixmap
    from timetrace.sync import app_icons

    path = tmp_path / "desktop.db"
    tracker = Store(path)
    tracker.open_app_interval("firefox", None, 1000)
    tracker.close()
    store = SyncStore(path)
    store.set_setting("host", "1")
    pixmap = QPixmap(32, 32)
    pixmap.fill(QColor(21, 54, 87))
    monkeypatch.setattr(app_icons, "resolve_icon", lambda resource: QIcon(pixmap))
    app_icons.LocalIconCollector(store).refresh()
    encoded = store.device_status()["icons"][store.app_label("firefox")]
    assert base64.b64decode(encoded) == bytes((21, 54, 87, 255)) * (24 * 24)


def test_same_icon_catalog_uploads_once(monkeypatch, tmp_path):
    import base64
    from contextlib import ExitStack, closing
    import json

    from timetrace.sync import network

    with ExitStack() as cleanup:
        hub_path = tmp_path / "hub.db"
        client_path = tmp_path / "desktop.db"
        cleanup.enter_context(closing(Store(hub_path)))
        cleanup.enter_context(closing(Store(client_path)))
        host = SyncStore(hub_path)
        desktop = SyncStore(client_path)
        pixels = base64.b64encode(bytes((2, 4, 8, 255)) * 576).decode()
        desktop.save_local_icons({"Editor": pixels})
        hub = cleanup.enter_context(closing(network.Hub(host, 0, host="127.0.0.1")))
        client = cleanup.enter_context(closing(network.DesktopSync(desktop)))
        monkeypatch.setattr(network, "PORT", hub.port)
        client._pair(hub.invite(), "127.0.0.1")

        uploads = []
        send = network.Frames.send

        def observe(frames, message):
            if message["type"] == "icons":
                uploads.append(message["icons"])
            return send(frames, message)

        monkeypatch.setattr(network.Frames, "send", observe)
        link = json.loads(desktop.setting("link"))
        client._sync(link)
        client._sync(link)

        assert uploads == [{"Editor": pixels}]
        assert host.icons(desktop.local.id) == {"Editor": pixels}
