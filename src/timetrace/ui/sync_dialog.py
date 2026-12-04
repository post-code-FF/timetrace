from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog, QFormLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout,
)

from timetrace.sync.network import local_ipv4_addresses


class SyncDialog(QDialog):
    def __init__(self, sync, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Синхронизация TimeTrace")
        self.setMinimumWidth(440)
        self._sync = sync
        layout = QVBoxLayout(self)
        help_text = QLabel(
            "Подключитесь к телефону или компьютеру с TimeTrace в той же сети. "
            "Экранное время и названия приложений будут доступны остальным "
            "устройствам, подключённым к этому центру."
        )
        help_text.setWordWrap(True)
        layout.addWidget(help_text)

        self._code = QLineEdit()
        self._code.setMaxLength(40)
        self._address = QLineEdit()
        self._address.setPlaceholderText("Оставьте пустым для поиска в сети")
        form = QFormLayout()
        form.addRow("Код подключения", self._code)
        form.addRow("IPv4-адрес центра", self._address)
        layout.addLayout(form)

        self._join = QPushButton("Подключиться")
        self._join.clicked.connect(self._join_hub)
        self._join.setAutoDefault(False)
        layout.addWidget(self._join)

        self._host = QPushButton("Получить код для подключения к этому компьютеру")
        self._host.clicked.connect(self._show_code)
        self._host.setAutoDefault(False)
        layout.addWidget(self._host)
        self._invitation = QLabel()
        self._invitation.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._invitation.hide()
        layout.addWidget(self._invitation)

        self._disconnect = QPushButton("Отключить синхронизацию")
        self._disconnect.clicked.connect(self._disconnect_sync)
        self._disconnect.setAutoDefault(False)
        layout.addWidget(self._disconnect)

        self._status = QLabel()
        self._status.setWordWrap(True)
        layout.addWidget(self._status)
        close_button = QPushButton("Закрыть")
        close_button.clicked.connect(self.accept)
        close_button.setAutoDefault(False)
        layout.addWidget(close_button)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh)
        self._timer.start(500)
        self._refresh()

    def _refresh(self):
        self._status.setText(self._sync.status)
        hosting = self._sync.hub is not None
        connected = bool(self._sync.store.setting("link"))
        busy = self._sync.status == "Подключение…"
        self._join.setEnabled(not hosting and not connected and not busy)
        self._host.setEnabled(not connected and not busy)
        self._disconnect.setEnabled((hosting or connected) and not busy)

    def _join_hub(self):
        try:
            self._sync.pair(self._code.text(), self._address.text().strip())
        except ValueError as exc:
            self._sync.status = str(exc)
        self._refresh()

    def _show_code(self):
        try:
            code = self._sync.host().invite()
            text = (
                " ".join(code[index:index + 6] for index in range(0, len(code), 6))
                + "\nКод действует 5 минут и используется один раз."
            )
            addresses = local_ipv4_addresses()
            if addresses:
                text += "\nIPv4: " + ", ".join(addresses)
            self._invitation.setText(text)
            self._invitation.show()
        except (OSError, ValueError):
            self._sync.status = "Не удалось запустить центр синхронизации."
        self._refresh()

    def _disconnect_sync(self):
        self._sync.disconnect()
        self._invitation.hide()
        self._refresh()
