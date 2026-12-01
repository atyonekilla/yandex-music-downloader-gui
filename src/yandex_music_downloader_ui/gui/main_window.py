"""Главное окно.

Раскладка по утверждённому макету: шапка с аккаунтом и ⚙, ссылка, предпросмотр
(обложка, название), папка, качество, потоки, «Скачать», вкладки с таблицей треков,
полоса прогресса с барсуком, «Отмена» и «Повторить ошибки».

Вход (4.2): кнопка аккаунта в шапке, токен в хранилище Windows, проверка при запуске.
Предпросмотр (4.3): ссылка проверяется через полсекунды после ввода, ошибки под полем,
клик по обложке или названию открывает страницу на music.yandex.ru.
Загрузка появится в шаге 4.4; пока кнопки загрузки показывают подсказку.
Временное меню «Барсук» переключает его состояния.
"""

import base64
from pathlib import Path

from PySide6.QtCore import QByteArray, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QAction,
    QDesktopServices,
    QPainter,
    QPainterPath,
    QPixmap,
    QStandardItem,
    QStandardItemModel,
)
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
from ..services.downloader import MAX_WORKERS
from ..services.jobs import QUALITIES
from .badger import BadgerProgress, BadgerState, app_icon
from .login_dialog import LoginDialog
from .preview import LinkPreview, PreviewState, PreviewStatus, describe
from .settings import QUALITY_LABELS, Settings, save_settings
from .theme import Colors, current_colors
from .workers import TaskRunner

APP_TITLE = "Yandex Music Downloader"
DEFAULT_SIZE = (900, 640)
MIN_SIZE = (760, 520)
COVER_SIZE = 116
COVER_RADIUS = 8
TRACK_COLUMNS = ["#", "Трек", "Исполнитель", "Статус", "Размер"]
NOT_YET = "Загрузка появится в шаге 4.4."
EMPTY_TITLE = "Вставьте ссылку"
EMPTY_SUBTITLE = "На альбом, плейлист, «Мне нравится», артиста или трек"
OPEN_HINT = "Открыть на music.yandex.ru"
NO_PLUS_HINT = "Без Плюса FLAC недоступен: скачается лучшее доступное качество"


class MainWindow(QMainWindow):
    def __init__(
        self,
        settings: Settings,
        settings_file: Path | None = None,
        auth: AuthBackend | None = None,
        preview: LinkPreview | None = None,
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
        self.account_button.setEnabled(False)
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
        button.setEnabled(True)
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
        self.runner.shutdown()
        self.settings.window_geometry = base64.b64encode(bytes(self.saveGeometry())).decode()
        self._save()
        super().closeEvent(event)

    # --- прочее ---------------------------------------------------------------------

    def apply_colors(self, colors: Colors) -> None:
        """Цвета, которые рисуются вручную (полоса прогресса), при смене темы."""
        self.progress.set_colors(colors.neutral_bg, colors.accent, colors.badger_outline)

    def _not_yet(self) -> None:
        QMessageBox.information(self, APP_TITLE, NOT_YET)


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
