"""Главное окно.

Раскладка по утверждённому макету: шапка с аккаунтом и ⚙, ссылка, предпросмотр
(обложка, название), папка, качество, потоки, «Скачать», вкладки с таблицей треков,
полоса прогресса с барсуком, «Отмена» и «Повторить ошибки».

Вход (4.2): кнопка аккаунта в шапке, токен в хранилище Windows, проверка при запуске.
Предпросмотр (4.3): ссылка проверяется через полсекунды после ввода, ошибки под полем,
клик по обложке или названию открывает страницу на music.yandex.ru.
Загрузка (4.4): «Скачать» → список треков → задание → загрузчик в фоне; таблица
треков, барсук, «Отмена», «Повторить ошибки», «Продолжить?» для начатого задания.
Задания (4.5): вкладки «Незавершённые» («Продолжить», «Удалить») и «История»
(«Открыть папку», «Удалить», «Очистить историю»). Файлы на диске не удаляются.
Настройки (4.6): ⚙ — шаблоны путей с проверкой и примером, облачко барсука.
Временное меню «Барсук» (до 4.7) во время настоящей загрузки неактивно.
"""

import base64
import os
import sqlite3
from pathlib import Path

from PySide6.QtCore import QByteArray, QModelIndex, QProcess, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QAction,
    QDesktopServices,
    QPainter,
    QPainterPath,
    QPixmap,
    QStandardItem,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QTableView,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..services.auth import AuthBackend, MemoryTokenStore, Session, TokenStorageError
from ..services.client import AuthError
from ..services.downloader import AUTH_STOPPED, MAX_WORKERS, JobFinished, TrackStarted
from ..services.jobs import QUALITIES, Job, JobStoreError, JobTrack, TrackStatus, default_db_path
from .badger import BadgerProgress, BadgerState, app_icon
from .download import DownloadController, Phase
from .jobs_view import ROW_COVER_RADIUS, ROW_COVER_SIZE, CoverCache, JobList, ListMode
from .login_dialog import LoginDialog
from .preview import LinkPreview, PreviewState, PreviewStatus, describe
from .settings import QUALITY_LABELS, Settings, save_settings
from .settings_dialog import SettingsDialog
from .theme import Colors, current_colors
from .track_model import RowState, TrackTableModel
from .workers import TaskRunner

APP_TITLE = "Yandex Music Downloader"
DEFAULT_SIZE = (900, 640)
MIN_SIZE = (760, 520)
COVER_SIZE = 116
COVER_RADIUS = 8
IDLE_STATUS = "Нет загрузки"
CONTINUE = "continue"
RESTART = "restart"
EMPTY_TITLE = "Вставьте ссылку"
EMPTY_SUBTITLE = "На альбом, плейлист, «Мне нравится», артиста или трек"
OPEN_HINT = "Открыть на music.yandex.ru"
SHUTDOWN_WAIT_MS = 60_000  # сколько ждать начатые треки при закрытии окна
NO_PLUS_HINT = "Без Плюса FLAC недоступен: скачается лучшее доступное качество"
UNFINISHED_TAB = "Незавершённые"
DOWNLOAD_INDEX, UNFINISHED_INDEX, HISTORY_INDEX = 0, 1, 2
FILES_STAY = "Скачанные файлы останутся на диске."


class MainWindow(QMainWindow):
    def __init__(
        self,
        settings: Settings,
        settings_file: Path | None = None,
        auth: AuthBackend | None = None,
        preview: LinkPreview | None = None,
        download: DownloadController | None = None,
    ) -> None:
        super().__init__()
        self.settings = settings
        self.settings_file = settings_file
        # По умолчанию — хранилище в памяти: окно без параметров не трогает систему.
        self.auth = auth or AuthBackend(MemoryTokenStore())
        self.runner = TaskRunner(self)
        self.session: Session | None = None
        self.login_dialog: LoginDialog | None = None
        self._offline = False
        self._cover_url: str | None = None
        self.preview = preview or LinkPreview(self.runner)
        self.preview.setParent(self)
        self.preview.state_changed.connect(self._show_preview)
        self.preview.cover_loaded.connect(self._show_cover)
        self.preview.auth_expired.connect(self._preview_auth_expired)
        self.download = download or DownloadController(self.runner)
        self.download.setParent(self)
        self.download.phase_changed.connect(self._phase_changed)
        self.download.listing_progress.connect(self._listing_progress)
        self.download.job_loaded.connect(self._job_loaded)
        self.download.event.connect(self._download_event)
        self.download.finished.connect(self._download_finished)
        self.download.failed.connect(self._download_failed)
        self.download.auth_expired.connect(self._preview_auth_expired)
        self._shown_target = None  # чья загрузка сейчас в таблице
        self._account_enabled = True
        self._failed_message = ""
        self.settings_dialog: SettingsDialog | None = None
        self.covers = CoverCache(self.runner, parent=self)
        self.covers.loaded.connect(self._job_cover_loaded)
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
        self._update_controls()
        self.refresh_jobs()
        self.check_saved_login()

    # --- построение ---------------------------------------------------------------

    def _build_header(self) -> QWidget:
        header = QWidget(objectName="header")
        row = QHBoxLayout(header)
        row.setContentsMargins(16, 10, 16, 10)
        row.addWidget(QLabel(APP_TITLE, objectName="appTitle"))
        row.addStretch(1)
        self.account_note = QLabel("", objectName="accountNote")
        self.account_note.hide()
        self.account_button = QPushButton("Войти", objectName="accountButton")
        self.account_button.clicked.connect(self._account_clicked)
        self.account_menu = QMenu(self)
        self.account_info_action = self.account_menu.addAction("")
        self.account_info_action.setEnabled(False)
        self.account_plus_action = self.account_menu.addAction("")
        self.account_plus_action.setEnabled(False)
        self.account_menu.addSeparator()
        self.logout_action = self.account_menu.addAction("Выйти")
        self.logout_action.triggered.connect(self.logout)
        row.addWidget(self.account_note)
        self.settings_button = QPushButton("⚙", objectName="settingsButton")
        self.settings_button.setToolTip("Настройки")
        self.settings_button.setFixedWidth(40)
        self.settings_button.clicked.connect(self.open_settings)
        row.addWidget(self.account_button)
        row.addWidget(self.settings_button)
        return header

    def _build_source(self) -> QWidget:
        box = QWidget()
        grid = QGridLayout(box)
        grid.setContentsMargins(16, 14, 16, 12)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)

        link_label = _muted("Ссылка")
        self.link_edit = QLineEdit(objectName="linkEdit")
        self.link_edit.setPlaceholderText("https://music.yandex.ru/album/20353")
        self.link_edit.setClearButtonEnabled(True)
        self.link_edit.textChanged.connect(self.preview.set_text)
        self.link_edit.returnPressed.connect(self.preview.check_now)
        self.link_message = QLabel("", objectName="linkMessage", wordWrap=True)
        self.link_message.hide()
        link_box = QVBoxLayout()
        link_box.setSpacing(4)
        link_box.addWidget(self.link_edit)
        link_box.addWidget(self.link_message)
        grid.addLayout(link_box, 0, 1, 1, 2)
        # Подпись на уровне поля, даже когда под полем появляется сообщение.
        link_label.setFixedHeight(self.link_edit.sizeHint().height())
        grid.addWidget(link_label, 0, 0, Qt.AlignmentFlag.AlignTop)

        self.cover = ClickableLabel("Обложка", objectName="cover")
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover.setFixedSize(COVER_SIZE, COVER_SIZE)
        self.cover.clicked.connect(self._open_source_page)
        grid.addWidget(self.cover, 1, 0, 3, 1, Qt.AlignmentFlag.AlignTop)

        info = QVBoxLayout()
        info.setSpacing(2)
        self.source_title = ClickableLabel(EMPTY_TITLE, objectName="sourceTitle")
        self.source_title.clicked.connect(self._open_source_page)
        self.source_subtitle = QLabel(EMPTY_SUBTITLE, objectName="muted")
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
        self.download_button.clicked.connect(self._download_clicked)
        opts.addWidget(self.download_button)
        grid.addLayout(opts, 3, 1, 1, 2)
        grid.setColumnStretch(1, 1)
        return box

    def _build_tabs(self) -> QWidget:
        self.tabs = QTabWidget(objectName="tabs")
        self.track_model = TrackTableModel(self)
        self.track_table = QTableView(objectName="trackTable")
        self.track_table.doubleClicked.connect(self._track_double_clicked)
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
        self.unfinished_list = JobList(ListMode.UNFINISHED)
        self.unfinished_list.primary_requested.connect(self.continue_job)
        self.unfinished_list.delete_requested.connect(self.delete_job)
        self.history_list = JobList(ListMode.HISTORY)
        self.history_list.primary_requested.connect(self.open_job_folder)
        self.history_list.delete_requested.connect(self.delete_job)
        self.history_list.clear_requested.connect(self.clear_history)
        for job_list in (self.unfinished_list, self.history_list):
            job_list.set_cover_maker(self._job_cover)
        self.tabs.addTab(self.unfinished_list, UNFINISHED_TAB)
        self.tabs.addTab(self.history_list, "История")
        self.tabs.setDocumentMode(True)
        self.tabs.currentChanged.connect(self._tab_changed)
        return self.tabs

    def _build_footer(self) -> QWidget:
        footer = QWidget()
        row = QHBoxLayout(footer)
        row.setContentsMargins(16, 8, 16, 12)
        row.setSpacing(12)
        self.progress = BadgerProgress()
        self.progress.set_bubble_mode(self.settings.bubble_mode)
        row.addWidget(self.progress, 1, Qt.AlignmentFlag.AlignBottom)
        self.status_label = QLabel(IDLE_STATUS, objectName="muted")
        row.addWidget(self.status_label, 0, Qt.AlignmentFlag.AlignBottom)
        self.cancel_button = QPushButton("■  Отмена", objectName="cancelButton")
        self.cancel_button.setProperty("role", "danger")
        self.cancel_button.clicked.connect(self._cancel_clicked)
        self.retry_button = QPushButton("↻  Повторить ошибки", objectName="retryButton")
        self.retry_button.setProperty("role", "warning")
        self.retry_button.clicked.connect(self._retry_clicked)
        self.retry_button.hide()
        row.addWidget(self.cancel_button, 0, Qt.AlignmentFlag.AlignBottom)
        row.addWidget(self.retry_button, 0, Qt.AlignmentFlag.AlignBottom)
        return footer

    def _build_debug_menu(self) -> None:
        """Временное меню (шаг 4.1): посмотреть барсука. Уберём в 4.7."""
        menu = self.menuBar().addMenu("Барсук (временно)")
        self.debug_menu = menu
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

    # --- аккаунт --------------------------------------------------------------------

    def check_saved_login(self) -> None:
        """Проверяет сохранённый токен в фоне (при запуске и по «Нет связи»)."""
        try:
            token = self.auth.store.load()
        except TokenStorageError:
            self._show_account(None, note="Хранилище Windows недоступно")
            return
        if not token:
            self._show_account(None)
            return
        self.account_button.setMenu(None)
        self.account_button.setText("Проверка входа…")
        self._account_enabled = False
        self._update_controls()
        self.account_button.setToolTip("")
        self.runner.start(
            lambda _task: self.auth.connect(token),
            on_done=self._login_succeeded,
            on_failed=self._saved_login_failed,
        )

    def _preview_auth_expired(self) -> None:
        """Яндекс отказал при предпросмотре: токен отозван, как при запуске."""
        self.session = None
        self.preview.client = None  # сообщение «Вход устарел» под полем оставляем
        self._saved_login_failed(AuthError("Токен недействителен"))

    def _saved_login_failed(self, exc: Exception) -> None:
        if isinstance(exc, AuthError):
            self._forget_token()
            self._show_account(None, note="Вход устарел — войдите снова")
            return
        # Нет сети или Яндекс не ответил: токен не трогаем, даём проверить снова.
        self._show_account(None)
        self._offline = True
        self.account_button.setText("Нет связи ↻")
        self.account_button.setToolTip(f"Нажмите, чтобы проверить снова.\n{exc}")

    def _account_clicked(self) -> None:
        if self.session is not None:
            return  # у кнопки меню, Qt откроет его сам
        if self._offline:
            self.check_saved_login()
        else:
            self.show_login()

    def show_login(self) -> None:
        self.login_dialog = LoginDialog(self.auth, self.runner, self)
        self.login_dialog.accepted.connect(self._login_dialog_accepted)
        self.login_dialog.finished.connect(self._login_dialog_closed)
        self.login_dialog.open()
        self.login_dialog.start()

    def _login_dialog_accepted(self) -> None:
        session = self.login_dialog.session if self.login_dialog else None
        if session is None:
            return
        note = None
        try:
            self.auth.store.save(session.token)
        except TokenStorageError:
            note = "Вход не сохранён: хранилище Windows недоступно"
        self._login_succeeded(session, note=note)

    def _login_dialog_closed(self, _result: int) -> None:
        if self.login_dialog is not None:
            self.login_dialog.deleteLater()
            self.login_dialog = None

    def _login_succeeded(self, session: Session, note: str | None = None) -> None:
        self.session = session
        self._show_account(session, note=note)
        self.preview.set_client(session.client)
        self._request_job_covers()

    def logout(self) -> None:
        self._forget_token()
        self.session = None
        self._show_account(None)
        self.preview.set_client(None)

    def _forget_token(self) -> None:
        try:
            self.auth.store.clear()
        except TokenStorageError:
            pass  # хранилище недоступно — там и так ничего не прочитать

    def _show_account(self, session: Session | None, note: str | None = None) -> None:
        self._offline = False
        button = self.account_button
        self._account_enabled = True
        self._update_controls()
        no_plus = False
        if session is None:
            button.setMenu(None)
            button.setText("Войти")
            button.setToolTip("Вход через Яндекс")
        else:
            acc = session.account
            no_plus = not acc.has_plus
            button.setText(f"{acc.name} · Плюс" if acc.has_plus else acc.name)
            button.setToolTip("")
            self.account_info_action.setText(f"{acc.name} ({acc.login})" if acc.login else acc.name)
            self.account_plus_action.setText(
                "Плюс: есть" if acc.has_plus else "Плюс: нет — FLAC недоступен"
            )
            button.setMenu(self.account_menu)
            if no_plus and note is None:
                note = "Без Плюса"
        self._set_lossless_hint(no_plus)
        if note:
            self.account_note.setText(note)
            self.account_note.setToolTip(NO_PLUS_HINT if note == "Без Плюса" else "")
            self.account_note.show()
        else:
            self.account_note.hide()

    def _set_lossless_hint(self, no_plus: bool) -> None:
        item = self.quality_combo.model().item(QUALITIES.index("lossless"))
        if isinstance(item, QStandardItem):
            item.setToolTip(NO_PLUS_HINT if no_plus else "")

    # --- предпросмотр -------------------------------------------------------------------

    def _show_preview(self, state: PreviewState) -> None:
        status = state.status
        new_link = status in (PreviewStatus.LOADING, PreviewStatus.READY, PreviewStatus.NEED_LOGIN)
        if new_link and not self.download.busy and state.target != self._shown_target:
            self._clear_download()  # результат прошлой загрузки виден до новой ссылки
        ready = status is PreviewStatus.READY
        if status is not PreviewStatus.READY or self._cover_url != state.info.cover_url:
            self._reset_cover()
        if ready:
            self.source_title.setText(state.info.title)
            self.source_subtitle.setText(describe(state.info))
            self._cover_url = state.info.cover_url
        elif status is PreviewStatus.LOADING:
            self.source_title.setText("Загружаю…")
            self.source_subtitle.setText("")
        elif status in (PreviewStatus.EMPTY, PreviewStatus.INVALID):
            self.source_title.setText(EMPTY_TITLE)
            self.source_subtitle.setText(EMPTY_SUBTITLE)
        else:  # NEED_LOGIN, ERROR: ссылка верная, но посмотреть не вышло
            self.source_title.setText(
                "Нужен вход" if status is PreviewStatus.NEED_LOGIN else "Не получилось открыть"
            )
            self.source_subtitle.setText("")
        for label in (self.cover, self.source_title):
            label.setCursor(
                Qt.CursorShape.PointingHandCursor if ready else Qt.CursorShape.ArrowCursor
            )
            label.setToolTip(OPEN_HINT if ready else "")

        tone = {
            PreviewStatus.INVALID: "error",
            PreviewStatus.ERROR: "error",
            PreviewStatus.NEED_LOGIN: "hint",
        }.get(status)
        self.link_message.setText(state.message if tone else "")
        self.link_message.setVisible(bool(tone))
        _set_style_property(self.link_message, "tone", tone or "")
        _set_style_property(self.link_edit, "error", tone == "error")

    def _show_cover(self, url: str, data: bytes) -> None:
        if url != self._cover_url:
            return
        pixmap = QPixmap()
        if pixmap.loadFromData(data):
            self.cover.setPixmap(_rounded(pixmap, COVER_SIZE, COVER_RADIUS))

    def _reset_cover(self) -> None:
        self._cover_url = None
        self.cover.setPixmap(QPixmap())
        self.cover.setText("Обложка")

    def _open_source_page(self) -> None:
        state = self.preview.state
        if state.status is PreviewStatus.READY and state.target is not None:
            self.open_url(state.target.web_url)

    def open_url(self, url: str) -> None:
        """Отдельный метод, чтобы в тестах не открывать браузер."""
        QDesktopServices.openUrl(QUrl(url))

    # --- загрузка -----------------------------------------------------------------------

    def _download_clicked(self) -> None:
        if self.download.busy:
            return
        state = self.preview.state
        if self.session is None:
            self._hint("Чтобы скачать, войдите")
            return
        if state.status is not PreviewStatus.READY or state.target is None:
            self._hint("Сначала вставьте ссылку и дождитесь, пока появится название")
            return
        folder_text = self.folder_edit.text().strip()
        if not folder_text:
            self._hint("Укажите папку для музыки")
            return
        self._folder_edited()
        folder = Path(folder_text)
        client = self.session.client
        workers = self.settings.workers
        try:
            existing = self.download.find_existing(state.target, folder)
        except (JobStoreError, sqlite3.Error, OSError) as exc:
            self.status_label.setText(f"База заданий недоступна: {exc}")
            return

        replace_id = None
        if existing is not None:
            choice = self._ask_continue(existing)
            if choice is None:
                return
            if choice == CONTINUE:
                self._shown_target = existing.target
                self.download.resume(client, existing, workers)
                return
            replace_id = existing.id

        self._shown_target = state.target
        self.track_model.clear()
        self.progress.set_value(0.0)
        self.progress.set_state(BadgerState.RUN)
        self.status_label.setText("Получаю список треков…")
        self.download.start_new(
            client,
            state.target,
            folder,
            self.settings.quality,
            (self.settings.album_template, self.settings.playlist_template),
            workers,
            replace_job_id=replace_id,
        )

    def _ask_continue(self, job: Job) -> str | None:
        """«Продолжить?» для начатого задания. Отдельный метод, чтобы подменить в тестах."""
        done = job.counts.get(TrackStatus.DONE, 0) + job.counts.get(TrackStatus.SKIPPED, 0)
        box = QMessageBox(self)
        box.setWindowTitle(APP_TITLE)
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(f"Задание «{job.title}» уже начато в этой папке: готово {done} из {job.total}.")
        box.setInformativeText(
            f"Продолжить его? Качество задания: {QUALITY_LABELS.get(job.quality, job.quality)}.\n"
            "«Начать заново» заново получит список треков; уже скачанные файлы не тронет."
        )
        go_on = box.addButton("Продолжить", QMessageBox.ButtonRole.AcceptRole)
        restart = box.addButton("Начать заново", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(go_on)
        box.exec()
        clicked = box.clickedButton()
        return CONTINUE if clicked is go_on else RESTART if clicked is restart else None

    def _cancel_clicked(self) -> None:
        if self.download.phase in (Phase.LISTING, Phase.DOWNLOADING):
            self.download.cancel()

    def _retry_clicked(self) -> None:
        if self.download.busy or self.download.job is None:
            return
        if self.session is None:
            self._hint("Чтобы повторить, войдите")
            return
        self.track_model.mark_failed_pending()
        self.progress.set_state(BadgerState.RUN)
        self.download.retry_failed(self.session.client, self.settings.workers)

    def _phase_changed(self, phase: str) -> None:
        if phase == Phase.STOPPING:
            self.status_label.setText("Останавливаю: дожидаюсь начатых треков…")
        self._update_controls()

    def _listing_progress(self, done: int, total: int | None) -> None:
        if not self.download.busy:
            return
        tail = f"{done} из {total}" if total else str(done)
        self.status_label.setText(f"Получаю список треков… {tail}")

    def _job_loaded(self, job: Job, tracks: list[JobTrack]) -> None:
        self._shown_target = job.target
        self.track_model.load(tracks, job.folder)
        self.progress.set_state(BadgerState.RUN)
        self._refresh_progress()
        self.refresh_jobs()

    def _download_event(self, event: object) -> None:
        row = self.track_model.apply(event)
        if row is not None and isinstance(event, TrackStarted):
            self.track_table.scrollTo(
                self.track_model.index(row, 0), QAbstractItemView.ScrollHint.EnsureVisible
            )
        if row is not None and self.download.phase is Phase.DOWNLOADING:
            self._refresh_progress()

    def _refresh_progress(self) -> None:
        counts = self.track_model.counts()
        total = sum(counts.values())
        done = counts[RowState.DONE] + counts[RowState.SKIPPED]
        errors = counts[RowState.FAILED]
        self.progress.set_value(done / total if total else 0.0)
        text = f"{done} из {total}"
        self.status_label.setText(text + (f" · ошибок {errors}" if errors else ""))

    def _download_finished(self, result: JobFinished | None) -> None:
        counts = self.track_model.counts()
        total = sum(counts.values())
        done = counts[RowState.DONE] + counts[RowState.SKIPPED]
        errors = counts[RowState.FAILED]
        self.progress.set_value(done / total if total else 0.0)
        if result is not None:
            pending = result.counts.get(TrackStatus.PENDING, 0)
            errors = result.counts.get(TrackStatus.FAILED, 0)
            if result.error == AUTH_STOPPED:
                self.progress.set_state(BadgerState.SAD, errors)
                self.status_label.setText(f"{done} из {total} · остановлено: войдите и продолжите")
            elif result.finished:
                self.progress.set_state(BadgerState.HAPPY)
                self.status_label.setText(f"Готово: {done} из {total}")
            elif errors and not result.cancelled and not pending:
                self.progress.set_state(BadgerState.SAD, errors)
                self.status_label.setText(f"{done} из {total} · ошибок {errors}")
            else:
                self.progress.set_state(BadgerState.SIT)
                tail = f" · ошибок {errors}" if errors else ""
                self.status_label.setText(f"Пауза: {done} из {total}{tail}")
        elif not self._failed_message:
            self.status_label.setText(IDLE_STATUS if total == 0 else f"Пауза: {done} из {total}")
        self._failed_message = ""
        self.retry_button.setVisible(errors > 0 and self.download.job is not None)
        self._update_controls()
        self.refresh_jobs()

    def _download_failed(self, message: str) -> None:
        self._failed_message = message
        self.status_label.setText(message)
        if self.track_model.rowCount() == 0:
            self.progress.set_state(BadgerState.SIT)

    def _clear_download(self) -> None:
        self._shown_target = None
        self.track_model.clear()
        self.retry_button.hide()
        self.progress.set_value(0.0)
        self.progress.set_state(BadgerState.RUN)
        self.status_label.setText(IDLE_STATUS)

    def _update_controls(self) -> None:
        busy = self.download.busy
        for widget in (
            self.link_edit,
            self.folder_edit,
            self.browse_button,
            self.quality_combo,
            self.workers_combo,
            self.download_button,
        ):
            widget.setEnabled(not busy)
        self.account_button.setEnabled(self._account_enabled and not busy)
        self.cancel_button.setEnabled(self.download.phase in (Phase.LISTING, Phase.DOWNLOADING))
        self.debug_menu.setEnabled(not busy)
        self.unfinished_list.set_enabled(not busy)
        self.history_list.set_enabled(not busy)
        if busy:
            self.retry_button.hide()

    def _hint(self, text: str) -> None:
        self.link_message.setText(text)
        _set_style_property(self.link_message, "tone", "hint")
        self.link_message.show()

    def _track_double_clicked(self, index: QModelIndex) -> None:
        row = self.track_model.row(index.row())
        if row.path is not None and row.path.is_file():
            self.reveal_file(row.path)

    def reveal_file(self, path: Path) -> None:
        """Показывает файл в Проводнике (выделенным). Отдельный метод для тестов."""
        if os.name == "nt":
            process = QProcess(self)
            process.setProgram("explorer.exe")
            process.setNativeArguments(f'/select,"{path}"')
            process.startDetached()
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    # --- задания: «Незавершённые» и «История» -----------------------------------------

    def refresh_jobs(self) -> None:
        """Перечитывает оба списка из базы и число в заголовке вкладки."""
        try:
            unfinished = self.download.unfinished_jobs()
            history = self.download.finished_jobs()
            folders = {job.id: self.download.job_folder(job) for job in unfinished + history}
        except (JobStoreError, sqlite3.Error, OSError) as exc:
            text = f"База заданий недоступна: {exc}"
            self.unfinished_list.show_error(text)
            self.history_list.show_error(text)
            self.tabs.setTabText(UNFINISHED_INDEX, UNFINISHED_TAB)
            return
        job = self.download.job
        active = job.id if self.download.busy and job is not None else None
        self.unfinished_list.set_jobs(unfinished, folders, active)
        self.history_list.set_jobs(history, folders, None)
        count = f" ({len(unfinished)})" if unfinished else ""
        self.tabs.setTabText(UNFINISHED_INDEX, UNFINISHED_TAB + count)
        self._request_job_covers()

    def _tab_changed(self, index: int) -> None:
        if index in (UNFINISHED_INDEX, HISTORY_INDEX):
            self.refresh_jobs()  # во время загрузки — свежие цифры

    def continue_job(self, job: Job) -> None:
        if self.download.busy:
            return
        if self.session is None:
            self.tabs.setCurrentIndex(DOWNLOAD_INDEX)
            self._hint("Чтобы продолжить, войдите")
            return
        # Поля показывают, что качается: ссылка, папка и качество задания.
        self._shown_target = job.target
        self.link_edit.setText(job.target.web_url)
        self.folder_edit.setText(str(job.folder))
        self._folder_edited()
        if job.quality in QUALITIES:
            self.quality_combo.setCurrentIndex(QUALITIES.index(job.quality))
        self.tabs.setCurrentIndex(DOWNLOAD_INDEX)
        self.track_model.clear()
        self.retry_button.hide()
        self.progress.set_value(0.0)
        self.progress.set_state(BadgerState.RUN)
        try:
            self.download.resume(self.session.client, job, self.settings.workers)
        except (JobStoreError, sqlite3.Error, OSError) as exc:
            self.status_label.setText(f"Не получилось продолжить: {exc}")
            self.refresh_jobs()

    def delete_job(self, job: Job) -> None:
        if self.download.busy:
            return
        if not self._confirm(f"Удалить задание «{job.title}»?", FILES_STAY):
            return
        try:
            self.download.delete_job(job.id)
        except (JobStoreError, sqlite3.Error, OSError) as exc:
            self.status_label.setText(f"Не получилось удалить: {exc}")
        if self.download.job is None:
            self.retry_button.hide()
        self.refresh_jobs()

    def clear_history(self) -> None:
        if self.download.busy or not self.history_list.rows:
            return
        if not self._confirm("Очистить историю?", FILES_STAY):
            return
        try:
            self.download.clear_history()
        except (JobStoreError, sqlite3.Error, OSError) as exc:
            self.status_label.setText(f"Не получилось очистить историю: {exc}")
        if self.download.job is None:
            self.retry_button.hide()
        self.refresh_jobs()

    def open_job_folder(self, job: Job) -> None:
        try:
            folder = self.download.job_folder(job)
        except (JobStoreError, sqlite3.Error, OSError):
            folder = job.folder
        if not folder.is_dir():
            folder = job.folder  # альбомную папку переименовали — откроем общую
        if not folder.is_dir():
            self._notify(f"Папка не найдена: {folder}")
            return
        self.open_folder(folder)

    def open_folder(self, path: Path) -> None:
        """Отдельный метод, чтобы в тестах не открывать Проводник."""
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _confirm(self, text: str, informative: str) -> bool:
        """Вопрос «Удалить / Отмена». Отдельный метод, чтобы подменить в тестах."""
        box = QMessageBox(self)
        box.setWindowTitle(APP_TITLE)
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(text)
        box.setInformativeText(informative)
        yes = box.addButton("Удалить", QMessageBox.ButtonRole.DestructiveRole)
        no = box.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(no)
        box.exec()
        return box.clickedButton() is yes

    def _notify(self, text: str) -> None:
        """Короткое сообщение. Отдельный метод, чтобы подменить в тестах."""
        QMessageBox.information(self, APP_TITLE, text)

    def _request_job_covers(self) -> None:
        client = self.session.client if self.session else None
        for job_list in (self.unfinished_list, self.history_list):
            for row in job_list.rows:
                if row.job.cover_url:
                    self.covers.request(client, row.job.cover_url)

    def _job_cover(self, url: str) -> QPixmap | None:
        data = self.covers.get(url)
        pixmap = QPixmap()
        if data is None or not pixmap.loadFromData(data):
            return None
        return _rounded(pixmap, ROW_COVER_SIZE, ROW_COVER_RADIUS)

    def _job_cover_loaded(self, url: str, _data: bytes) -> None:
        pixmap = self._job_cover(url)
        if pixmap is not None:
            self.unfinished_list.set_cover(url, pixmap)
            self.history_list.set_cover(url, pixmap)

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
        if self.login_dialog is not None:
            self.login_dialog.reject()
        # Тихо останавливаемся: начатые треки докачиваются, остальное — при следующем запуске.
        self.download.shutdown(SHUTDOWN_WAIT_MS if self.download.busy else 5000)
        self.runner.shutdown()
        self.settings.window_geometry = base64.b64encode(bytes(self.saveGeometry())).decode()
        self._save()
        super().closeEvent(event)

    # --- прочее ---------------------------------------------------------------------

    def apply_colors(self, colors: Colors) -> None:
        """Цвета, которые рисуются вручную (полоса прогресса), при смене темы."""
        self.progress.set_colors(colors.neutral_bg, colors.accent, colors.badger_outline)
        self.track_model.set_colors(
            {
                RowState.PENDING: colors.muted,
                RowState.ACTIVE: colors.accent_text,
                RowState.DONE: colors.success_text,
                RowState.SKIPPED: colors.muted,
                RowState.FAILED: colors.danger_text,
            }
        )

    def open_settings(self) -> None:
        """⚙: окно настроек. Можно и во время загрузки — текущее задание не меняется."""
        if self.settings_dialog is not None:
            self.settings_dialog.raise_()
            return
        folder = self.folder_edit.text().strip() or self.settings.folder
        dialog = SettingsDialog(self.settings, folder, default_db_path().parent, self)
        dialog.accepted.connect(lambda: self._settings_accepted(dialog))
        dialog.finished.connect(self._settings_closed)
        self.settings_dialog = dialog
        dialog.open()

    def _settings_accepted(self, dialog: SettingsDialog) -> None:
        values = dialog.values()
        values.apply_to(self.settings)
        self.progress.set_bubble_mode(values.bubble_mode)
        self._save()

    def _settings_closed(self, _result: int) -> None:
        if self.settings_dialog is not None:
            self.settings_dialog.deleteLater()
            self.settings_dialog = None


class ClickableLabel(QLabel):
    """Надпись, которая реагирует на щелчок (обложка и название источника)."""

    clicked = Signal()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 — имя метода Qt
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(
            event.position().toPoint()
        ):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


def _rounded(pixmap: QPixmap, size: int, radius: int) -> QPixmap:
    """Квадрат size×size со скруглёнными углами, как у заглушки обложки."""
    scaled = pixmap.scaled(
        size,
        size,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    result = QPixmap(size, size)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(0, 0, size, size, radius, radius)
    painter.setClipPath(path)
    painter.drawPixmap((size - scaled.width()) // 2, (size - scaled.height()) // 2, scaled)
    painter.end()
    return result


def _set_style_property(widget: QWidget, name: str, value) -> None:
    """Меняет свойство для QSS и перерисовывает виджет с новым стилем."""
    if widget.property(name) == value:
        return
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def _muted(text: str) -> QLabel:
    label = QLabel(text, objectName="muted")
    label.setMinimumWidth(60)
    return label


def _status_text(state: BadgerState, value: float) -> str:
    done = round(value * 15)
    return {
        BadgerState.RUN: f"{done} из 15",
        BadgerState.SIT: f"Пауза: {done} из 15",
        BadgerState.SAD: f"{done} из 15 · ошибок 2",
        BadgerState.HAPPY: "Готово: 15 из 15",
    }[state]
