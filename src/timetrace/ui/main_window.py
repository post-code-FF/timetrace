# src/timetrace/ui/main_window.py
from datetime import datetime, tzinfo
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from timetrace.app_names import display_name
from timetrace.app_color import color_for_resource_class
from timetrace.app_list_widget import AppListWidget, format_duration
from timetrace.db import Store, day_bounds_ts
from timetrace.sync.storage import SyncStore
from timetrace.ui.date_nav import DateNavBar
from timetrace.ui.time_ruler import TimeRulerWidget
from timetrace.ui.timeline_widget import TimelineTrackWidget

PRESENCE_COLORS = {"active": (46, 204, 64), "idle": (219, 68, 55), "sleep": (219, 68, 55)}
PRESENCE_LABELS = {"active": "Активен", "idle": "Не у компьютера", "sleep": "Спящий режим"}


class MainWindow(QMainWindow):
    settingsRequested = Signal()
    syncRequested = Signal()

    def __init__(
        self,
        store: Store,
        tz: tzinfo,
        now_provider: Callable[[], datetime] | None = None,
        parent: QWidget | None = None,
        *,
        sync_store: SyncStore | None = None,
    ) -> None:
        super().__init__(parent)
        self._store = store
        self._tz = tz
        self._sync_store = sync_store
        self._devices = None
        self._device_buttons = {}
        self._remote_tracks = {}
        self._selected_device = sync_store.local.id if sync_store else None
        self._now_provider = now_provider or (lambda: datetime.now(tz))

        self.setWindowTitle("TimeTrace")
        self.setMinimumSize(760, 620)
        self.resize(1000, 820)

        central = QWidget(self)
        layout = QVBoxLayout(central)

        top_row = QHBoxLayout()
        self._date_nav = DateNavBar(self._now_provider().date())
        self._settings_button = QToolButton()
        self._settings_button.setText("⚙")
        self._settings_button.clicked.connect(self.settingsRequested.emit)
        top_row.addWidget(self._date_nav)
        top_row.addStretch()
        if sync_store:
            sync_button = QToolButton()
            sync_button.setText("Синхронизация")
            sync_button.clicked.connect(self.syncRequested.emit)
            top_row.addWidget(sync_button)
        top_row.addWidget(self._settings_button)
        layout.addLayout(top_row)

        self._device_scroll = QScrollArea()
        self._device_scroll.setFrameShape(QScrollArea.NoFrame)
        self._device_scroll.setWidgetResizable(True)
        self._device_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        device_bar = QWidget()
        self._device_layout = QHBoxLayout(device_bar)
        self._device_layout.setContentsMargins(0, 0, 0, 0)
        self._device_layout.setAlignment(Qt.AlignLeft)
        self._device_scroll.setWidget(device_bar)
        self._device_scroll.setMaximumHeight(55)
        self._device_scroll.hide()
        layout.addWidget(self._device_scroll)

        self.time_ruler = TimeRulerWidget(tz)
        self.presence_track = TimelineTrackWidget()
        self.app_track = TimelineTrackWidget()
        self.presence_track.set_timezone(tz)
        self.app_track.set_timezone(tz)
        track_panel = QWidget()
        tracks = self._track_layout = QGridLayout(track_panel)
        tracks.setContentsMargins(0, 0, 0, 0)
        tracks.setHorizontalSpacing(8)
        tracks.setColumnStretch(1, 1)
        tracks.addWidget(self.time_ruler, 0, 1)
        self._presence_label = QLabel("Активность")
        self._presence_label.setTextFormat(Qt.PlainText)
        self._presence_label.setWordWrap(True)
        self._presence_label.setMaximumWidth(185)
        tracks.addWidget(self._presence_label, 1, 0)
        tracks.addWidget(self.presence_track, 1, 1)
        tracks.addWidget(QLabel("Приложения"), 2, 0)
        tracks.addWidget(self.app_track, 2, 1)
        self._track_scroll = QScrollArea()
        self._track_scroll.setFrameShape(QScrollArea.NoFrame)
        self._track_scroll.setWidgetResizable(True)
        self._track_scroll.setWidget(track_panel)
        layout.addWidget(self._track_scroll, stretch=3)

        self.app_list = AppListWidget()
        layout.addWidget(self.app_list, stretch=4)

        self.setCentralWidget(central)

        self.app_track.segmentHovered.connect(self.app_list.set_highlighted_resource_class)
        self.app_track.set_segment_label_resolver(lambda name: name)
        self.presence_track.set_segment_label_resolver(
            lambda state: PRESENCE_LABELS.get(state, state)
        )

        self._date_nav.dateChanged.connect(lambda _d: self.refresh())
        self.refresh()

    def _select_device(self, selection: str) -> None:
        self._selected_device = selection
        self.refresh()

    def _update_device_buttons(self, devices) -> None:
        if devices == self._devices:
            return
        self._devices = devices
        for button in self._device_buttons.values():
            self._device_layout.removeWidget(button)
            button.deleteLater()
        self._device_buttons.clear()
        if not devices:
            self._device_scroll.hide()
            self._selected_device = self._sync_store.local.id
            return
        entries = [("all", "Все"), (self._sync_store.local.id, self._sync_store.local.label)]
        entries.extend((device.id, device.label) for device in devices)
        for key, label in entries:
            button = QToolButton()
            button.setText(label)
            button.setCheckable(True)
            button.clicked.connect(lambda _checked, key=key: self._select_device(key))
            self._device_layout.addWidget(button)
            self._device_buttons[key] = button
        if self._selected_device not in self._device_buttons:
            self._selected_device = self._sync_store.local.id
        self._device_scroll.show()

    def _update_remote_tracks(self, devices) -> None:
        if list(self._remote_tracks) == devices:
            return
        for widgets in self._remote_tracks.values():
            for widget in widgets:
                self._track_layout.removeWidget(widget)
                widget.deleteLater()
        self._remote_tracks.clear()
        for index, device in enumerate(devices):
            row = 3 + index * 2
            label = QLabel(f"{device.label}\nАктивность")
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            label.setMaximumWidth(185)
            apps_label = QLabel("Приложения")
            presence = TimelineTrackWidget()
            apps = TimelineTrackWidget()
            presence.set_segment_label_resolver(lambda state: PRESENCE_LABELS.get(state, state))
            apps.set_segment_label_resolver(lambda name: name)
            apps.segmentHovered.connect(self.app_list.set_highlighted_resource_class)
            for track in (presence, apps):
                track.setMinimumHeight(28)
                track.set_timezone(self._tz)
            self._track_layout.addWidget(label, row, 0)
            self._track_layout.addWidget(presence, row, 1)
            self._track_layout.addWidget(apps_label, row + 1, 0)
            self._track_layout.addWidget(apps, row + 1, 1)
            self._remote_tracks[device] = label, presence, apps_label, apps

    @staticmethod
    def _render_tracks(presence_track, app_track, presence_rows, app_rows, start, end, now):
        presence_track.set_intervals([
            (r.start_ts, r.end_ts, PRESENCE_COLORS.get(r.state, (128, 128, 128)), r.state)
            for r in presence_rows
        ], start, end)
        applications = []
        for r in app_rows:
            name = r.display_label or display_name(r.resource_class, r.window_title)
            applications.append((r.start_ts, r.end_ts, color_for_resource_class(name), name))
        app_track.set_intervals(applications, start, end)
        presence_track.set_current_time_ts(now)
        app_track.set_current_time_ts(now)

    def refresh(self) -> None:
        selected_day = self._date_nav.selected_date()
        day_start, day_end = day_bounds_ts(selected_day, self._tz)
        now = self._now_provider()
        now_ts = int(now.timestamp() * 1000)
        marker = now_ts if selected_day == now.date() else None
        devices = self._sync_store.devices() if self._sync_store else []
        if self._sync_store:
            self._update_device_buttons(devices)
        for key, button in self._device_buttons.items():
            button.setChecked(key == self._selected_device)

        remote_selection = next((d for d in devices if d.id == self._selected_device), None)
        if remote_selection:
            presence = self._sync_store.presence(remote_selection.id, day_start, day_end)
            apps = self._sync_store.apps(remote_selection.id, day_start, day_end)
        else:
            presence = self._store.presence_intervals_for_day(day_start, day_end, now_ts)
            apps = self._store.app_intervals_for_day(day_start, day_end, now_ts)

        remote_devices = devices if self._selected_device == "all" else []
        local_label = self._sync_store.local.label if remote_devices else None
        self._presence_label.setText(f"{local_label}\nАктивность" if local_label else "Активность")
        self._update_remote_tracks(remote_devices)
        remotes = {
            device: (self._sync_store.presence(device.id, day_start, day_end),
                     self._sync_store.apps(device.id, day_start, day_end))
            for device in remote_devices
        }
        total_presence = presence + [row for rows, _ in remotes.values() for row in rows]
        total_apps = apps + [row for _, rows in remotes.values() for row in rows]
        span = total_presence or total_apps
        start = min((r.start_ts for r in span), default=day_start)
        end = max((r.end_ts for r in span), default=day_start)

        self.time_ruler.set_range(start, end)
        self.time_ruler.set_current_time_ts(marker)
        self._render_tracks(self.presence_track, self.app_track, presence, apps, start, end, marker)
        for device, (rows, app_rows) in remotes.items():
            _, presence_track, _, app_track = self._remote_tracks[device]
            self._render_tracks(presence_track, app_track, rows, app_rows, start, end, marker)

        self.app_list.set_intervals(total_apps)
        active_total_ms = sum(
            max(0, r.end_ts - r.start_ts) for r in total_presence if r.state == "active"
        )
        self.app_list.set_total_label_text(f"Всего: {format_duration(active_total_ms)}")
