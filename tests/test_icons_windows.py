import os
import sys
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from timetrace.icons import icon_png


@pytest.mark.skipif(sys.platform != "win32", reason="Windows executable icons")
def test_extracts_icon_from_system_executable():
    exe = Path(os.environ["WINDIR"]) / "System32" / "notepad.exe"
    png = icon_png(str(exe))
    assert png.startswith(b"\x89PNG")
    with Image.open(BytesIO(png)) as image:
        assert image.mode == "RGBA"
        assert max(image.size) <= 128
        assert image.getchannel("A").getextrema()[1] > 0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows executable icons")
def test_missing_executable_has_no_icon():
    assert icon_png("C:\\nonexistent\\app.exe") == b""