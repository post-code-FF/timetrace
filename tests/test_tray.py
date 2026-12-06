import sys

import pytest
from PySide6.QtCore import QSize
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QWidget

from timetrace.icons import app_icon
from timetrace.ui.tray import TrayIcon


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS application icon")
def test_macos_application_icon_uses_the_rounded_square_asset(qtbot):
    from importlib import resources

    path = resources.files("timetrace.assets") / "macos-icon.png"
    icon = app_icon().pixmap(128, 128).toImage()
    assert not icon.isNull()
    assert icon == QIcon(str(path)).pixmap(128, 128).toImage()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS menu bar integration")
def test_macos_tray_uses_a_monochrome_retina_template(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    icon = TrayIcon(window, on_quit=lambda: None).icon()
    assert icon.isMask()
    for scale in (1.0, 2.0):
        pixmap = icon.pixmap(QSize(18, 18), scale)
        assert not pixmap.isNull()
        assert pixmap.devicePixelRatio() == scale
        image = pixmap.toImage()
        pixels = [image.pixelColor(x, y) for x in range(image.width()) for y in range(image.height())]
        assert any(color.alpha() == 0 for color in pixels)
        assert any(color.alpha() == 255 for color in pixels)
        assert all(color.red() == color.green() == color.blue() == 0 for color in pixels if color.alpha())


@pytest.mark.parametrize("platform", ("linux", "win32"))
def test_other_platforms_keep_the_application_icon(qtbot, monkeypatch, platform):
    from importlib import resources

    window = QWidget()
    qtbot.addWidget(window)
    path = resources.files("timetrace.assets") / "icon.png"
    expected = QIcon(str(path)).pixmap(24, 24).toImage()
    monkeypatch.setattr(sys, "platform", platform)
    icon = TrayIcon(window, on_quit=lambda: None).icon()
    assert not icon.isMask()
    assert icon.pixmap(24, 24).toImage() == expected



def test_activation_toggles_window_visibility(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    window.show()

    tray = TrayIcon(window, on_quit=lambda: None)
    tray._toggle_window()
    assert window.isVisible() is False
    tray._toggle_window()
    assert window.isVisible() is True


def test_quit_action_invokes_callback(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    calls = []
    tray = TrayIcon(window, on_quit=lambda: calls.append(True))
    tray._on_quit()
    assert calls == [True]


def test_menu_has_toggle_and_quit_actions(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    tray = TrayIcon(window, on_quit=lambda: None)
    action_texts = [a.text() for a in tray.contextMenu().actions()]
    assert "Показать/Скрыть" in action_texts
    assert "Выход" in action_texts
