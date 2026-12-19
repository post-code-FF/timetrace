import hashlib
import io
import time
from pathlib import Path

import pytest

from timetrace import updates
from timetrace.service import Core


def release(version="1.10.0", prefix="timetrace-git"):
    return dict(tag_name="v"+version, draft=False, prerelease=False, assets=[
        dict(name=f"{prefix}-{version}-1-x86_64.pkg.tar.zst", size=5,
             digest="sha256:"+hashlib.sha256(b"valid").hexdigest())])


def test_select_release_and_preview_isolation():
    assert updates.select(release(), "1.9.9", "arch").version == "1.10.0"
    assert updates.select(release(), "1.10.0", "arch") is None
    assert updates.select(release(), "2.0.0", "arch") is None
    assert updates.select(dict(release(), prerelease=True), "1.0.0", "arch") is None
    assert updates.select(release(), "1.0.0", "preview") is None
    asset = updates.select(release(prefix="timetrace-preview"), "1.0.0", "preview")
    assert asset.name.startswith("timetrace-preview-")
    assert updates.install_command(asset, Path("/tmp") / asset.name)[:3] == ["/usr/bin/pkexec","/usr/bin/pacman","-U"]
    broken = release()
    broken["assets"][0].pop("digest")
    with pytest.raises(ValueError):
        updates.select(broken, "1.0.0", "arch")


def test_verify_before_install(tmp_path, monkeypatch):
    asset = updates.select(release(), "1.0.0", "arch")
    monkeypatch.setattr(updates, "open_url", lambda url: io.BytesIO(b"valid"))
    assert updates.download(asset, tmp_path).read_bytes() == b"valid"
    for payload in (b"other", b"v", b"valid2"):
        dest = tmp_path / payload.hex()
        dest.mkdir()
        monkeypatch.setattr(updates, "open_url", lambda url: io.BytesIO(payload))
        with pytest.raises(ValueError):
            updates.download(asset, dest)
        assert not list(dest.iterdir())


def test_settings_schedule_and_manual_check(tmp_path, monkeypatch):
    path = tmp_path/"data.db"
    monkeypatch.setattr(updates, "latest", lambda: release())
    monkeypatch.setattr(updates, "target", lambda: "arch")
    installed = []
    monkeypatch.setattr(updates, "install", lambda asset: installed.append(asset.version))
    with Core(path, headless=True) as core:
        def call(method, **params):
            return core.dispatch(dict(id=1,v=1,method=method,params=params))
        assert call("status")["result"]["updates"]["version"]
        assert "error" in call("settings", updateHours=-1)
        assert "error" in call("settings", autoInstall="false")
        call("settings", updateHours=0)
        assert "error" not in call("updates", action="check")
        for _ in range(100):
            if not call("status")["result"]["updates"]["busy"]:
                break
            time.sleep(.01)
        assert call("status")["result"]["updates"]["available"] == "1.10.0"
        assert not installed
        call("settings", autoInstall=True, updateHours=6)
        assert not core.updater.due(6)
        core.updater.start(automatic=True)
        for _ in range(100):
            if not call("status")["result"]["updates"]["busy"]:
                break
            time.sleep(.01)
        assert installed == ["1.10.0"]
    with Core(path, headless=True) as core:
        assert core.preferences()["autoInstall"] is True
        assert core.preferences()["updateHours"] == 6
        assert not core.updater.due(6)
