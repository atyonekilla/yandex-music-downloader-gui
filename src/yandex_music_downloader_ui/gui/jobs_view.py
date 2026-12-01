"""Вкладки «Незавершённые» и «История»: списки заданий из базы.

Список только показывает задания и сообщает окну, что нажали: «Продолжить»,
«Удалить», «Открыть папку», «Очистить историю». Саму работу делает окно.
Файлы на диске отсюда не удаляются никогда — только записи о заданиях.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..core.links import TargetKind
from ..services.jobs import Job, TrackStatus
from ..services.resolver import resized_cover_url
from .workers import TaskRunner

ROW_COVER_SIZE = 40
ROW_COVER_RADIUS = 6
ROW_COVER_URL_SIZE = "80x80"  # вдвое больше, чтобы было чётко на экранах с масштабом
FOLDER_MISSING = "Папка не найдена — при продолжении создастся заново"
NOW_DOWNLOADING = "Сейчас качается"
EMPTY_UNFINISHED = (
    "Незавершённых заданий нет.\nСюда попадают загрузки, которые остановили или не докачали."
)
EMPTY_HISTORY = "История пуста.\nЗдесь будут полностью скачанные альбомы и плейлисты."

KIND_LABELS = {
    TargetKind.ALBUM: "Альбом",
    TargetKind.TRACK: "Трек",
    TargetKind.PLAYLIST: "Плейлист",
    TargetKind.ARTIST: "Исполнитель",
}

MONTHS = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)  # fmt: skip


class ListMode(StrEnum):
    UNFINISHED = "unfinished"
    HISTORY = "history"


# --- подписи ------------------------------------------------------------------------------


def format_when(iso: str, now: datetime | None = None) -> str:
    """«сегодня, 14:05», «вчера, 21:40», «1 декабря, 14:05», «1 декабря 2025, 14:05»."""
    try:
        moment = datetime.fromisoformat(iso).astimezone()  # в местное время
    except ValueError:
        return iso
    now = (now or datetime.now().astimezone()).astimezone(moment.tzinfo)
    clock = moment.strftime("%H:%M")
    day = moment.date()
    if day == now.date():
        return f"сегодня, {clock}"
    if day == now.date() - timedelta(days=1):
        return f"вчера, {clock}"
    date = f"{day.day} {MONTHS[day.month - 1]}"
    if day.year != now.year:
        date += f" {day.year}"
    return f"{date}, {clock}"


def progress_text(job: Job, mode: ListMode) -> str:
    counts = job.counts
    done = counts.get(TrackStatus.DONE, 0) + counts.get(TrackStatus.SKIPPED, 0)
    text = f"{done} из {job.total}"
    if mode is ListMode.HISTORY:
        skipped = counts.get(TrackStatus.SKIPPED, 0)
        return text + (f" · пропущено {skipped}" if skipped else "")
    errors = counts.get(TrackStatus.FAILED, 0)
    return text + (f" · ошибок {errors}" if errors else "")


def subtitle_text(job: Job) -> str:
    parts = [job.subtitle, KIND_LABELS.get(job.target.kind)]
    return " · ".join(p for p in parts if p)


# --- обложки --------------------------------------------------------------------------------


def _retrieve(client: Any, url: str) -> bytes:
    return client.request.retrieve(url)


class CoverCache(QObject):
    """Маленькие обложки для списков: грузятся в фоне один раз и запоминаются."""

    loaded = Signal(str, object)  # (cover_url задания, байты картинки)

    def __init__(
        self,
        runner: TaskRunner,
        fetch: Callable[[Any, str], bytes] = _retrieve,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.runner = runner
        self.fetch = fetch
        self._data: dict[str, bytes] = {}
        self._pending: set[str] = set()

    def get(self, url: str) -> bytes | None:
        return self._data.get(url)

    def request(self, client: Any, url: str) -> None:
        if client is None or url in self._data or url in self._pending:
            return
        self._pending.add(url)
        small = resized_cover_url(url, ROW_COVER_URL_SIZE)

        def done(data: bytes) -> None:
            self._pending.discard(url)
            self._data[url] = data
            self.loaded.emit(url, data)

        # Без обложки строка всё равно понятна: ошибку молча пропускаем.
        self.runner.start(
            lambda _task: self.fetch(client, small),
            on_done=done,
            on_failed=lambda _exc: self._pending.discard(url),
        )


# --- строка задания -------------------------------------------------------------------------


class ElidedLabel(QLabel):
    """Надпись, которая не влезла, обрезается слева с «…»: конец пути важнее начала."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.full_text = text
        self.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(160)
        self._elide()

    def set_full_text(self, text: str) -> None:
        self.full_text = text
        self._elide()

    def resizeEvent(self, event) -> None:  # noqa: N802 — имя метода Qt
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        width = max(self.width(), self.minimumWidth())
        text = self.fontMetrics().elidedText(self.full_text, Qt.TextElideMode.ElideLeft, width)
        if text != self.text():
            self.setText(text)


@dataclass
class RowView:
    """Что показано в строке — для тестов и снимков."""

    title: str
    subtitle: str
    progress: str
    place: str
    warning: str


class JobRow(QFrame):
    """Одна строка: обложка, название, прогресс, папка и время, кнопки."""

    primary_clicked = Signal(object)  # «Продолжить» или «Открыть папку»
    delete_clicked = Signal(object)

    def __init__(
        self, job: Job, folder: Path, mode: ListMode, active: bool, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent, objectName="jobRow")
        self.job = job
        self.folder = folder
        self.mode = mode
        self.active = active

        row = QHBoxLayout(self)
        row.setContentsMargins(10, 8, 10, 8)
        row.setSpacing(12)
        self.cover = QLabel(objectName="jobCover")
        self.cover.setFixedSize(ROW_COVER_SIZE, ROW_COVER_SIZE)
        row.addWidget(self.cover, 0, Qt.AlignmentFlag.AlignTop)

        left = QVBoxLayout()
        left.setSpacing(2)
        self.title_label = QLabel(job.title, objectName="jobTitle")
        self.subtitle_label = QLabel(subtitle_text(job), objectName="muted")
        left.addWidget(self.title_label)
        left.addWidget(self.subtitle_label)
        left.addStretch(1)
        row.addLayout(left, 1)

        right = QVBoxLayout()
        right.setSpacing(2)
        self.progress_label = QLabel(progress_text(job, mode), objectName="jobProgress")
        self.progress_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.place_label = ElidedLabel(f"{folder} · {format_when(job.updated_at)}")
        self.place_label.setObjectName("muted")
        self.place_label.setToolTip(str(folder))
        warning = ""
        if active:
            warning = NOW_DOWNLOADING
        elif mode is ListMode.UNFINISHED and not job.folder.is_dir():
            warning = FOLDER_MISSING
        self.warning_label = QLabel(warning, objectName="jobWarning")
        self.warning_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.warning_label.setVisible(bool(warning))
        right.addWidget(self.progress_label)
        right.addWidget(self.place_label)
        right.addWidget(self.warning_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        primary = "▶  Продолжить" if mode is ListMode.UNFINISHED else "Открыть папку"
        self.primary_button = QPushButton(primary, objectName="jobPrimary")
        if mode is ListMode.UNFINISHED:
            self.primary_button.setProperty("role", "primary")
        self.primary_button.clicked.connect(lambda: self.primary_clicked.emit(self.job))
        self.delete_button = QPushButton("Удалить", objectName="jobDelete")
        self.delete_button.setToolTip("Удалить запись. Скачанные файлы останутся на диске")
        self.delete_button.clicked.connect(lambda: self.delete_clicked.emit(self.job))
        buttons.addWidget(self.primary_button)
        buttons.addWidget(self.delete_button)
        right.addLayout(buttons)
        row.addLayout(right, 1)
        self.set_enabled(True)

    def set_enabled(self, enabled: bool) -> None:
        """Во время загрузки строки не трогаем; качающееся задание — тем более."""
        allowed = enabled and not self.active
        self.primary_button.setEnabled(allowed or (enabled and self.mode is ListMode.HISTORY))
        self.delete_button.setEnabled(allowed)

    def set_cover(self, pixmap: QPixmap) -> None:
        self.cover.setPixmap(pixmap)

    def view(self) -> RowView:
        return RowView(
            self.title_label.text(),
            self.subtitle_label.text(),
            self.progress_label.text(),
            self.place_label.full_text,
            self.warning_label.text() if self.warning_label.isVisibleTo(self) else "",
        )

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 — имя метода Qt
        if event.button() == Qt.MouseButton.LeftButton and self.primary_button.isEnabled():
            self.primary_clicked.emit(self.job)
        super().mouseDoubleClickEvent(event)


# --- список ---------------------------------------------------------------------------------


class JobList(QWidget):
    primary_requested = Signal(object)  # Job: продолжить или открыть папку
    delete_requested = Signal(object)  # Job
    clear_requested = Signal()  # только в истории

    def __init__(self, mode: ListMode, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.mode = mode
        self.rows: list[JobRow] = []
        self._enabled = True
        self._cover_maker: Callable[[str], QPixmap | None] = lambda _url: None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 8, 16, 0)
        outer.setSpacing(6)
        self.message = QLabel("", objectName="muted", alignment=Qt.AlignmentFlag.AlignCenter)
        self.message.setWordWrap(True)
        outer.addWidget(self.message, 1)

        self.scroll = QScrollArea(objectName="jobScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.container = QWidget(objectName="jobContainer")
        self.rows_layout = QVBoxLayout(self.container)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(6)
        self.rows_layout.addStretch(1)
        self.scroll.setWidget(self.container)
        outer.addWidget(self.scroll, 1)

        self.clear_button: QPushButton | None = None
        if mode is ListMode.HISTORY:
            bottom = QHBoxLayout()
            bottom.addStretch(1)
            self.clear_button = QPushButton("Очистить историю", objectName="clearHistory")
            self.clear_button.setToolTip("Удалить все записи истории. Файлы останутся на диске")
            self.clear_button.clicked.connect(self.clear_requested)
            bottom.addWidget(self.clear_button)
            outer.addLayout(bottom)
        self._show_message(self._empty_text())

    def set_cover_maker(self, maker: Callable[[str], QPixmap | None]) -> None:
        """Как получить готовую картинку по cover_url (из кэша окна)."""
        self._cover_maker = maker

    def set_jobs(self, jobs: list[Job], folders: dict[int, Path], active_id: int | None) -> None:
        for row in self.rows:
            row.setParent(None)
            row.deleteLater()
        self.rows = []
        for job in jobs:
            row = JobRow(job, folders.get(job.id, job.folder), self.mode, job.id == active_id)
            row.primary_clicked.connect(self.primary_requested)
            row.delete_clicked.connect(self.delete_requested)
            row.set_enabled(self._enabled)
            if job.cover_url and (pixmap := self._cover_maker(job.cover_url)) is not None:
                row.set_cover(pixmap)
            self.rows_layout.insertWidget(self.rows_layout.count() - 1, row)
            self.rows.append(row)
        if jobs:
            self.message.hide()
            self.scroll.show()
        else:
            self._show_message(self._empty_text())
        self._update_clear()

    def show_error(self, text: str) -> None:
        self.set_jobs([], {}, None)
        self._show_message(text)

    def set_cover(self, url: str, pixmap: QPixmap) -> None:
        for row in self.rows:
            if row.job.cover_url == url:
                row.set_cover(pixmap)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        for row in self.rows:
            row.set_enabled(enabled)
        self._update_clear()

    def views(self) -> list[RowView]:
        return [row.view() for row in self.rows]

    def _update_clear(self) -> None:
        if self.clear_button is not None:
            self.clear_button.setEnabled(self._enabled and bool(self.rows))

    def _show_message(self, text: str) -> None:
        self.message.setText(text)
        self.message.show()
        self.scroll.hide()

    def _empty_text(self) -> str:
        return EMPTY_UNFINISHED if self.mode is ListMode.UNFINISHED else EMPTY_HISTORY
