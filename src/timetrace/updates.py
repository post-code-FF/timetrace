"""Desktop release checks. No URL, executable or path comes from the WebView."""
import hashlib
import json
import os
import platform
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from . import __version__, paths
from .subprocess_env import system_subprocess_env

REPO = "post-code-FF/timetrace"
NAMES = {
    "arch": "timetrace-git-{}-1-x86_64.pkg.tar.zst",
    "preview": "timetrace-preview-{}-1-x86_64.pkg.tar.zst",
    "deb": "timetrace_{}_amd64.deb",
    "rpm": "timetrace-{}-1.x86_64.rpm",
    "windows": "TimeTrace-{}-Windows-x64-Setup.exe",
    "mac": "TimeTrace-{}-macOS-arm64.dmg",
}


def target():
    machine = platform.machine().lower()
    if sys.platform == "darwin" and machine == "arm64":
        return "mac"
    if machine not in ("x86_64", "amd64"):
        return None
    if sys.platform == "win32":
        return "windows"
    if sys.platform.startswith("linux"):
        if paths.APP_SLUG == "timetrace-preview":
            return "preview"
        for tool, kind in (("pacman","arch"), ("dpkg","deb"), ("rpm","rpm")):
            if Path("/usr/bin", tool).is_file():
                return kind
    return None


class GithubRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if url.scheme != "https" or url.hostname not in (
                "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"):
            raise ValueError("Unexpected redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_url(url):
    request = urllib.request.Request(url, headers={"User-Agent": f"TimeTrace/{__version__}"})
    return urllib.request.build_opener(GithubRedirect()).open(request, timeout=20)


def latest():
    with open_url(f"https://api.github.com/repos/{REPO}/releases/latest") as response:
        return json.loads(response.read(2*1024*1024))


@dataclass(frozen=True)
class Asset:
    version: str
    kind: str
    name: str
    size: int
    digest: str


def select(release, current, kind):
    if release["draft"] or release["prerelease"]:
        return None
    match = re.fullmatch(r"v([0-9]+\.[0-9]+\.[0-9]+)", release["tag_name"])
    if not match:
        raise ValueError("Invalid version")
    version = match[1]
    if tuple(map(int, version.split("."))) <= tuple(map(int, current.split("-")[0].split("."))):
        return None
    name = NAMES[kind].format(version)
    for asset in release["assets"]:
        if asset["name"] == name:
            digest = asset.get("digest") or ""
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest) or not 0 < asset["size"] <= 512*1024**2:
                raise ValueError("Invalid release metadata")
            return Asset(version, kind, name, asset["size"], digest[7:])
    return None


def download(asset, folder):
    path = folder / asset.name
    url = f"https://github.com/{REPO}/releases/download/v{asset.version}/{asset.name}"
    digest = hashlib.sha256()
    with open_url(url) as response, tempfile.NamedTemporaryFile(dir=folder, delete=False) as out:
        partial = Path(out.name)
        try:
            while chunk := response.read(256*1024):
                if out.tell()+len(chunk) > asset.size:
                    raise ValueError("Oversized asset")
                digest.update(chunk)
                out.write(chunk)
            if out.tell() != asset.size or digest.hexdigest() != asset.digest:
                raise ValueError("Damaged asset")
            out.close()
            partial.replace(path)
        finally:
            out.close()
            partial.unlink(missing_ok=True)
    return path


def install_command(asset, path):
    if asset.kind == "windows":
        return [str(path), "/SILENT", "/NORESTART", "/CLOSEAPPLICATIONS"]
    commands = {"arch": ["pacman", "-U", "--noconfirm"],
                "preview": ["pacman", "-U", "--noconfirm"],
                "deb": ["dpkg", "--install"], "rpm": ["rpm", "-U"]}
    tool, *args = commands[asset.kind]
    return ["/usr/bin/pkexec", "/usr/bin/"+tool, *args, str(path)]


def _install_mac(path):
    shell = Path(os.environ["TIMETRACE_SHELL"]).resolve()
    app = shell.parents[2]
    if app.name != "TimeTrace.app" or shell.parent.name != "MacOS":
        raise ValueError("Unknown bundle")
    mount = path.parent / "image"
    mount.mkdir()
    subprocess.run(["/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint",
                    mount, path], check=True, stdout=subprocess.DEVNULL)
    try:
        with tempfile.TemporaryDirectory(dir=app.parent) as stage:
            new, old = Path(stage)/"TimeTrace.app", Path(stage)/"old.app"
            subprocess.run(["/usr/bin/ditto", mount/"TimeTrace.app", new], check=True)
            subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", new], check=True)
            app.rename(old)
            try:
                new.rename(app)
            except OSError:
                old.rename(app)
                raise
    finally:
        subprocess.run(["/usr/bin/hdiutil", "detach", mount], stdout=subprocess.DEVNULL)


def install(asset):
    if not getattr(sys, "frozen", False) or asset.kind != target():
        raise ValueError("Not an installed build")
    with tempfile.TemporaryDirectory(prefix="timetrace-") as directory:
        path = download(asset, Path(directory))
        if asset.kind == "mac":
            return _install_mac(path)
        subprocess.run(install_command(asset, path), check=True, env=system_subprocess_env(),
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class Updater:
    def __init__(self, store, closed):
        self.store = store
        self.closed = closed
        self.asset = None
        self.message = ""
        self.busy = False
        self.installed = False
        self.checked = int(store.setting("updateChecked") or 0)

    def due(self, hours):
        return bool(hours and not self.busy and not self.installed and
                    time.time() >= self.checked + hours*3600)

    def status(self):
        asset = self.asset
        return dict(version=__version__, preview=paths.APP_SLUG == "timetrace-preview",
                    busy=self.busy, message=self.message, checked=self.checked,
                    available=asset.version if asset else None)

    def start(self, *, automatic=False, installing=False):
        if self.busy or self.installed:
            return self.status()
        if installing and not self.asset:
            raise ValueError("Check first")
        self.busy = True
        self.message = "Устанавливаем обновление…" if installing else "Проверяем GitHub…"
        threading.Thread(target=self._run, args=(automatic, installing), daemon=True).start()
        return self.status()

    def _run(self, automatic, installing):
        try:
            if not installing:
                self.checked = int(time.time())
                self.store.set_setting("updateChecked", str(self.checked))
                self.asset = None
                kind = target()
                if not kind:
                    self.message = "Для этой платформы нет пакета."
                    return
                self.asset = select(latest(), __version__, kind)
                if not self.asset:
                    self.message = "Новых пакетов для этой версии нет."
                    return
                self.message = f"Доступна версия {self.asset.version}"
                installing = automatic and self.store.setting("autoInstall") == "1"
            if installing and not self.closed.is_set():
                self.message = "Загружаем и устанавливаем обновление…"
                install(self.asset)
                self.installed = True
                self.asset = None
                self.message = "Обновление установлено. Перезапустите TimeTrace."
        except (OSError, sqlite3.Error, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            self.message = ("Установка отменена или завершилась с ошибкой." if installing else
                            "Не удалось проверить обновления на GitHub.")
        finally:
            self.busy = False
