"""Главное окно (шаг 4.1 — каркас без сети).

Раскладка по утверждённому макету: шапка с аккаунтом и ⚙, ссылка, предпросмотр
(обложка, название), папка, качество, потоки, «Скачать», вкладки с таблицей треков,
полоса прогресса с барсуком, «Отмена» и «Повторить ошибки».

Вход, предпросмотр и загрузка появятся в шагах 4.2–4.4; сейчас эти кнопки
показывают подсказку. Временное меню «Барсук» переключает его состояния.
"""

import base64
from pathlib import Path

from PySide6.QtCore import QByteArray, Qt, QTimer
from PySide6.QtGui import QAction, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTableView,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..services.downloader import MAX_WORKERS
from ..services.jobs import QUALITIES
from .badger import BadgerProgress, BadgerState, app_icon
from .settings import QUALITY_LABELS, Settings, save_settings
from .theme import Colors, current_colors

APP_TITLE = "Yandex Music Downloader"
DEFAULT_SIZE = (900, 640)
MIN_SIZE = (760, 520)
COVER_SIZE = 116
TRACK_COLUMNS = ["#", "Трек", "Исполнитель", "Статус", "Размер"]
NOT_YET = "Появится на следующих шагах: вход — 4.2, предпросмотр — 4.3, загрузка — 4.4."


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings, settings_file: Path | None = None) -> None:
        super().__init__()
        self.settings = settings
        self.settings_file = settings_file
        self.setWindowTitle(APP_TITLE)
        self.setWindowIcon(app_icon())
        self.setMinimumSize(*MIN_SIZE)
        self.resize(*DEFAULT_SIZE)

        central = QWidget(objectName="central")
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_header())
        root.addWidget(self._build_source(), 0)
        root.addWidget(self._build_tabs(), 1)
        root.addWidget(self._build_footer(), 0)
        self.setCentralWidget(central)
        self._build_debug_menu()

        self._restore_geometry()
        self.apply_colors(current_colors())
        self._demo_timer = QTimer(self)
        self._demo_timer.setInterval(60)
        self._demo_timer.timeout.connect(self._demo_step)

    # --- построение ---------------------------------------------------------------

    def _build_header(self) -> QWidget:
        header = QWidget(objectName="header")
        row = QHBoxLayout(header)
        row.setContentsMargins(16, 10, 16, 10)
        row.addWidget(QLabel(APP_TITLE, objectName="appTitle"))
        row.addStretch(1)
        self.account_button = QPushButton("Войти", objectName="accountButton")
        self.account_button.setToolTip("Вход через Яндекс появится в шаге 4.2")
        self.account_button.clicked.connect(self._not_yet)
        self.settings_button = QPushButton("⚙", objectName="settingsButton")
        self.settings_button.setToolTip("Настройки")
        self.settings_button.setFixedWidth(40)
        self.settings_button.clicked.connect(self._not_yet)
        row.addWidget(self.account_button)
        row.addWidget(self.settings_button)
        return header

    def _build_source(self) -> QWidget:
        box = QWidget()
        grid = QGridLayout(box)
        grid.setContentsMargins(16, 14, 16, 12)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)

        grid.addWidget(_muted("Ссылка"), 0, 0)
        self.link_edit = QLineEdit(objectName="linkEdit")
        self.link_edit.setPlaceholderText("https://music.yandex.ru/album/20353")
        self.link_edit.setClearButtonEnabled(True)
        grid.addWidget(self.link_edit, 0, 1, 1, 2)

        self.cover = QLabel("Обложка", objectName="cover", alignment=Qt.AlignmentFlag.AlignCenter)
        self.cover.setFixedSize(COVER_SIZE, COVER_SIZE)
        grid.addWidget(self.cover, 1, 0, 3, 1, Qt.AlignmentFlag.AlignTop)

        info = QVBoxLayout()
        info.setSpacing(2)
        self.source_title = QLabel("Вставьте ссылку", objectName="sourceTitle")
        self.source_subtitle = QLabel(
            "На альбом, плейлист, «Мне нравится», артиста или трек", objectName="muted"
        )
        info.addWidget(self.source_title)
        info.addWidget(self.source_subtitle)
        grid.addLayout(info, 1, 1, 1, 2)

        folder_row = QHBoxLayout()
        folder_row.addWidget(_muted("Папка"))
        self.folder_edit = QLineEdit(self.settings.folder, objectName="folderEdit")
        self.folder_edit.editingFinished.connect(self._folder_edited)
        self.browse_button = QPushButton("Обзор", objectName="browseButton")
        self.browse_button.clicked.connect(self._browse)
        folder_row.addWidget(self.folder_edit, 1)
        folder_row.addWidget(self.browse_button)
        grid.addLayout(folder_row, 2, 1, 1, 2)

        opts = QHBoxLayout()
        opts.addWidget(_muted("Качество"))
        self.quality_combo = QComboBox(objectName="qualityCombo")
        for key in QUALITIES:
            self.quality_combo.addItem(QUALITY_LABELS[key], key)
        self.quality_combo.setCurrentIndex(QUALITIES.index(self.settings.quality))
        self.quality_combo.currentIndexChanged.connect(self._quality_changed)
        opts.addWidget(self.quality_combo)
        opts.addSpacing(10)
        opts.addWidget(_muted("Потоки"))
        self.workers_combo = QComboBox(objectName="workersCombo")
        for n in range(1, MAX_WORKERS + 1):
            self.workers_combo.addItem(str(n), n)
        self.workers_combo.setCurrentIndex(self.settings.workers - 1)
        self.workers_combo.currentIndexChanged.connect(self._workers_changed)
        opts.addWidget(self.workers_combo)
        opts.addStretch(1)
        self.download_button = QPushButton("⤓  Скачать", objectName="downloadButton")
        self.download_button.setProperty("role", "primary")
        self.download_button.clicked.connect(self._not_yet)
        opts.addWidget(self.download_button)
        grid.addLayout(opts, 3, 1, 1, 2)
        grid.setColumnStretch(1, 1)
        return box

    def _build_tabs(self) -> QWidget:
        self.tabs = QTabWidget(objectName="tabs")
        self.track_model = QStandardItemModel(0, len(TRACK_COLUMNS), self)
        self.track_model.setHorizontalHeaderLabels(TRACK_COLUMNS)
        self.track_table = QTableView(objectName="trackTable")
        self.track_table.setModel(self.track_model)
        self.track_table.verticalHeader().hide()
        self.track_table.setShowGrid(False)
        self.track_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.track_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.track_table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for col, width in ((0, 40), (2, 160), (3, 140), (4, 80)):
            self.track_table.setColumnWidth(col, width)

        wrap = QWidget()
        lay = QVBoxLayout(wrap)
        lay.setContentsMargins(16, 0, 16, 0)
        lay.addWidget(self.track_table)
        self.tabs.addTab(wrap, "Загрузка")
        self.tabs.addTab(_placeholder("Незавершённые задания появятся в шаге 4.5"), "Незавершённые")
        self.tabs.addTab(_placeholder("История появится в шаге 4.5"), "История")
        self.tabs.setDocumentMode(True)
        return self.tabs

    def _build_footer(self) -> QWidget:
        footer = QWidget()
        row = QHBoxLayout(footer)
        row.setContentsMargins(16, 8, 16, 12)
        row.setSpacing(12)
        self.progress = BadgerProgress()
        self.progress.set_bubble_mode(self.settings.bubble_mode)
        row.addWidget(self.progress, 1, Qt.AlignmentFlag.AlignBottom)
        self.status_label = QLabel("Нет загрузки", objectName="muted")
        row.addWidget(self.status_label, 0, Qt.AlignmentFlag.AlignBottom)
        self.cancel_button = QPushButton("■  Отмена", objectName="cancelButton")
        self.cancel_button.setProperty("role", "danger")
        self.cancel_button.clicked.connect(self._not_yet)
        self.retry_button = QPushButton("↻  Повторить ошибки", objectName="retryButton")
        self.retry_button.setProperty("role", "warning")
        self.retry_button.clicked.connect(self._not_yet)
        row.addWidget(self.cancel_button, 0, Qt.AlignmentFlag.AlignBottom)
        row.addWidget(self.retry_button, 0, Qt.AlignmentFlag.AlignBottom)
        return footer

    def _build_debug_menu(self) -> None:
        """Временное меню (шаг 4.1): посмотреть барсука. Уберём в 4.7."""
        menu = self.menuBar().addMenu("Барсук (временно)")
        self.badger_actions: dict[BadgerState, QAction] = {}
        names = {
            BadgerState.RUN: "Бежит",
            BadgerState.SIT: "Пауза",
            BadgerState.SAD: "Ошибки",
            BadgerState.HAPPY: "Готово",
        }
        for state, name in names.items():
            action = menu.addAction(name)
            action.triggered.connect(lambda _=False, s=state: self.show_badger(s))
            self.badger_actions[state] = action
        menu.addSeparator()
        self.demo_action = menu.addAction("Пробежка 0 → 100 %")
        self.demo_action.triggered.connect(self.start_demo)
        mode_menu = menu.addMenu("Облачко")
        for mode, name in (("icon", "Значок"), ("text", "Текст"), ("both", "Оба")):
            mode_menu.addAction(name).triggered.connect(
                lambda _=False, m=mode: self.set_bubble_mode(m)
            )

    # --- барсук -------------------------------------------------------------------

    def show_badger(self, state: BadgerState) -> None:
        self._demo_timer.stop()
        errors = 2 if state is BadgerState.SAD else 0
        if state is BadgerState.HAPPY:
            self.progress.set_value(1.0)
        elif self.progress.value() >= 1.0:
            self.progress.set_value(0.66)
        self.progress.set_state(state, errors)
        self.status_label.setText(_status_text(state, self.progress.value()))

    def start_demo(self) -> None:
        self.progress.set_value(0.0)
        self.progress.set_state(BadgerState.RUN)
        self._demo_timer.start()

    def _demo_step(self) -> None:
        value = min(1.0, self.progress.value() + 0.005)
        self.progress.set_value(value)
        self.status_label.setText(_status_text(BadgerState.RUN, value))
        if value >= 1.0:
            self._demo_timer.stop()
            self.show_badger(BadgerState.HAPPY)

    def set_bubble_mode(self, mode: str) -> None:
        self.settings.bubble_mode = mode
        self.progress.set_bubble_mode(mode)
        self._save()

    # --- настройки ------------------------------------------------------------------

    def _browse(self) -> None:
        folder = self._ask_folder(self.folder_edit.text())
        if folder:
            self.folder_edit.setText(folder)
            self._folder_edited()

    def _ask_folder(self, start: str) -> str:
        """Отдельный метод, чтобы в тестах подменить диалог."""
        return QFileDialog.getExistingDirectory(self, "Папка для музыки", start)

    def _folder_edited(self) -> None:
        text = self.folder_edit.text().strip()
        if text and text != self.settings.folder:
            self.settings.folder = text
            self._save()

    def _quality_changed(self, index: int) -> None:
        self.settings.quality = self.quality_combo.itemData(index)
        self._save()

    def _workers_changed(self, index: int) -> None:
        self.settings.workers = self.workers_combo.itemData(index)
        self._save()

    def _save(self) -> None:
        try:
            save_settings(self.settings, self.settings_file)
        except OSError as exc:
            self.status_label.setText(f"Не удалось сохранить настройки: {exc}")

    def _restore_geometry(self) -> None:
        if not self.settings.window_geometry:
            return
        try:
            raw = base64.b64decode(self.settings.window_geometry)
        except ValueError:
            return
        self.restoreGeometry(QByteArray(raw))

    def closeEvent(self, event) -> None:  # noqa: N802 — имя метода Qt
        self.settings.window_geometry = base64.b64encode(bytes(self.saveGeometry())).decode()
        self._save()
        super().closeEvent(event)

    # --- прочее ---------------------------------------------------------------------

    def apply_colors(self, colors: Colors) -> None:
        """Цвета, которые рисуются вручную (полоса прогресса), при смене темы."""
        self.progress.set_colors(colors.neutral_bg, colors.accent, colors.badger_outline)

    def _not_yet(self) -> None:
        QMessageBox.information(self, APP_TITLE, NOT_YET)


def _muted(text: str) -> QLabel:
    label = QLabel(text, objectName="muted")
    label.setMinimumWidth(60)
    return label


def _placeholder(text: str) -> QWidget:
    w = QFrame()
    lay = QVBoxLayout(w)
    label = QLabel(text, objectName="muted", alignment=Qt.AlignmentFlag.AlignCenter)
    lay.addWidget(label)
    return w


def _status_text(state: BadgerState, value: float) -> str:
    done = round(value * 15)
    return {
        BadgerState.RUN: f"{done} из 15",
        BadgerState.SIT: f"Пауза: {done} из 15",
        BadgerState.SAD: f"{done} из 15 · ошибок 2",
        BadgerState.HAPPY: "Готово: 15 из 15",
    }[state]
