"""Derive game binaries only inside known installations, never by scanning a library recursively."""
import ntpath
import os
import shlex
from itertools import islice
from pathlib import Path


def game_binary(name):
    stem = name.casefold().removesuffix(".exe")
    return (stem not in {"start", "setup", "install", "cmd", "explorer", "steam", "conhost",
                         "rundll32", "regsvr32", "msiexec", "services", "winedevice", "wineboot"}
            and not stem.startswith(("unins", "crs-", "vc_redist", "vcredist", "dxsetup"))
            and not any(token in stem for token in ("launcher", "crash", "updater", "redist",
                        "helper", "overlay", "protocolselector", "anticheat", "anti_cheat", "uninstall", "installer")))


def wine_paths(command):
    try:
        args = shlex.split(command)
    except ValueError:
        return []
    return [arg for arg in args if arg.casefold().endswith(".exe") and not arg.startswith("-")]


def installation_binaries(root):
    if not root.is_absolute() or root in (Path.home(), Path("/"), Path.home()/"Downloads"):
        return
    folders = [root]
    for folder in folders:
        try:
            for path in islice(folder.iterdir(), 2048):
                name = path.name.casefold()
                if path.is_symlink():
                    continue
                if name.endswith(".exe") and game_binary(name) and path.is_file():
                    yield str(path).casefold() if os.name == "nt" else name
                elif name in {"bin", "bin64", "binaries", "x64", "win64", "win32"} and len(folders) < 24:
                    folders.append(path)
                elif folder == root and len(folders) < 24 and name != "engine" and path.is_dir():
                    sub = path / "Binaries"
                    if sub.is_dir() and not sub.is_symlink():
                        folders.append(sub)
        except OSError:
            continue


def wine_binaries(path):
    name = ntpath.basename(path).casefold()
    if game_binary(name):
        yield name
    elif "launcher" in name:
        yield from installation_binaries(Path(path).parent)
