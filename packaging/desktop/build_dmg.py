"""Package a signed TimeTrace.app using the Finder layout from v1.0.0."""

import hashlib
import plistlib
import subprocess
import sys
import tempfile
from pathlib import Path

from dmgbuild import build_dmg
from ds_store import DSStore

BACKGROUND = Path(__file__).resolve().with_name("macos-background.tiff")
ICON = BACKGROUND.with_name("TimeTrace.icns")
LOCATIONS = {"TimeTrace.app": (166, 209), "Applications": (514, 209)}


def verify_image(dmg: Path, mount: Path) -> None:
    subprocess.run(["hdiutil", "verify", dmg], check=True)
    mount.mkdir()
    subprocess.run(
        ["hdiutil", "attach", "-readonly", "-nobrowse", "-noautoopen", "-mountpoint", mount, dmg],
        check=True,
    )
    try:
        subprocess.run(["codesign", "--verify", "--deep", "--strict", mount / "TimeTrace.app"], check=True)
        if (mount / "Applications").readlink() != Path("/Applications"):
            raise ValueError("Invalid Applications link")
        if (mount / ".VolumeIcon.icns").read_bytes() != ICON.read_bytes():
            raise ValueError("Incorrect DMG icon")
        if (mount / ".background.tiff").read_bytes() != BACKGROUND.read_bytes():
            raise ValueError("Incorrect DMG background")
        with DSStore.open(str(mount / ".DS_Store"), "r") as store:
            view = store["."]["icvp"]
            if view["backgroundType"] != 2 or not view["backgroundImageAlias"]:
                raise ValueError("Finder background is missing")
            for name, location in LOCATIONS.items():
                if store[name]["Iloc"] != location:
                    raise ValueError(f"Incorrect Finder position for {name}")
    finally:
        subprocess.run(["hdiutil", "detach", mount], check=True)


def package(app: Path, output: Path) -> None:
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    version = info["CFBundleShortVersionString"]
    app_icon = app / "Contents/Resources" / info["CFBundleIconFile"]
    if app_icon.read_bytes() != ICON.read_bytes():
        raise ValueError("Use packaging/desktop/TimeTrace.icns before signing the app")
    dmg = output / f"TimeTrace-{version}-macOS-arm64.dmg"
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        image = Path(tmp) / dmg.name
        build_dmg(
            str(image),
            f"TimeTrace {version}",
            settings={
                "format": "UDZO",
                "filesystem": "HFS+",
                "files": [str(app)],
                "symlinks": {"Applications": "/Applications"},
                "icon": str(ICON),
                "background": str(BACKGROUND),
                "window_rect": ((220, 135), (680, 440)),
                "icon_size": 136,
                "text_size": 15,
                "icon_locations": LOCATIONS,
                "show_icon_preview": False,
                "default_view": "icon-view",
            },
            lookForHiDPI=False,  # The TIFF already contains both 1x and 2x images.
        )
        verify_image(image, Path(tmp) / "mounted")
        with image.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        image.replace(dmg)
        dmg.with_suffix(".dmg.sha256").write_text(f"{digest}  {dmg.name}\n")
        print(f"{digest}  {dmg}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Usage: build_dmg.py TimeTrace.app output-directory")
    package(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
