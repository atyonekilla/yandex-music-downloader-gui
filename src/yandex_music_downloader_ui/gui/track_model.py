"""Таблица треков задания: строка на трек, статус обновляется по событиям загрузчика.

Строка ищется по номеру трека в задании (``position``) через словарь, поэтому
событие по 600-му треку не перебирает всю таблицу.
"""

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtGui import QColor

from ..services.downloader import (
    JobFinished,
    TrackDone,
    TrackFailed,
    TrackSkipped,
    TrackStarted,
)
from ..services.jobs import JobTrack, TrackStatus

COLUMNS = ["#", "Трек", "Исполнитель", "Статус", "Размер"]
COL_NUMBER, COL_TITLE, COL_ARTISTS, COL_STATUS, COL_SIZE = range(5)


class RowState(StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    DONE = "done"
    SKIPPED = "skipped"
    FAILED = "failed"


@dataclass
class Row:
    position: int
    title: str
    artists: str
    state: RowState
    status: str
    detail: str = ""  # полный текст ошибки или причины пропуска — во всплывающую подсказку
    size: int | None = None
    path: Path | None = None  # полный путь к скачанному файлу


def codec_label(codec: str, bitrate: int) -> str:
    """flac-mp4 → FLAC, aac-mp4 и 256 → AAC 256."""
    name = codec.lower()
    if name.startswith("flac"):
        return "FLAC"
    kind = "MP3" if name.startswith("mp3") else "AAC"
    return f"{kind} {bitrate}" if bitrate else kind


def format_size(size: int | None) -> str:
    if size is None:
        return ""
    if size < 1024 * 1024:
        return f"{max(1, round(size / 1024))} КБ"
    return f"{size / 1024 / 1024:.1f} МБ".replace(".", ",")


class TrackTableModel(QAbstractTableModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rows: list[Row] = []
        self._index: dict[int, int] = {}  # position → номер строки
        self._folder = Path()
        self._colors: dict[RowState, QColor] = {}

    # --- данные ---------------------------------------------------------------------

    def load(self, tracks: list[JobTrack], folder: Path) -> None:
        self.beginResetModel()
        self._folder = folder
        self._rows = [self._row_from_track(t) for t in tracks]
        self._index = {row.position: i for i, row in enumerate(self._rows)}
        self.endResetModel()

    def clear(self) -> None:
        self.load([], Path())

    def _row_from_track(self, t: JobTrack) -> Row:
        row = Row(t.position, t.title, t.artists, RowState.PENDING, "Ожидает")
        if t.status is TrackStatus.DONE and t.final_path:
            path = self._folder / t.final_path
            row.state, row.status, row.path = RowState.DONE, "Готово", path
            try:
                row.size = path.stat().st_size
            except OSError:
                row.size = None
        elif t.status is TrackStatus.SKIPPED:
            row.state, row.status, row.detail = RowState.SKIPPED, _skipped(t.error), t.error or ""
        elif t.status is TrackStatus.FAILED:
            row.state, row.status, row.detail = RowState.FAILED, _failed(t.error), t.error or ""
        return row

    def apply(self, event: object) -> int | None:
        """Обновляет строку по событию. Возвращает номер строки (для прокрутки)."""
        if isinstance(event, JobFinished):
            self.reset_active()
            return None
        position = getattr(event, "position", None)
        i = self._index.get(position) if position is not None else None
        if i is None:
            return None
        row = self._rows[i]
        if isinstance(event, TrackStarted):
            row.state, row.status, row.detail = RowState.ACTIVE, "Качается…", ""
        elif isinstance(event, TrackDone):
            row.state = RowState.DONE
            row.status = f"Готово · {codec_label(event.codec, event.bitrate)}"
            row.size, row.path, row.detail = event.size, self._folder / event.path, ""
        elif isinstance(event, TrackSkipped):
            row.state, row.status, row.detail = (
                RowState.SKIPPED,
                _skipped(event.reason),
                event.reason,
            )
        elif isinstance(event, TrackFailed):
            row.state, row.status, row.detail = RowState.FAILED, _failed(event.error), event.error
        else:
            return None
        self.dataChanged.emit(self.index(i, 0), self.index(i, len(COLUMNS) - 1))
        return i

    def reset_active(self) -> None:
        """После остановки: «Качается…», так и не начатое, снова «Ожидает»."""
        for i, row in enumerate(self._rows):
            if row.state is RowState.ACTIVE:
                row.state, row.status = RowState.PENDING, "Ожидает"
                self.dataChanged.emit(self.index(i, 0), self.index(i, len(COLUMNS) - 1))

    def mark_failed_pending(self) -> None:
        """«Повторить ошибки»: красные строки снова ждут."""
        for i, row in enumerate(self._rows):
            if row.state is RowState.FAILED:
                row.state, row.status, row.detail = RowState.PENDING, "Ожидает", ""
                self.dataChanged.emit(self.index(i, 0), self.index(i, len(COLUMNS) - 1))

    def counts(self) -> dict[RowState, int]:
        result = dict.fromkeys(RowState, 0)
        for row in self._rows:
            result[row.state] += 1
        return result

    def row(self, i: int) -> Row:
        return self._rows[i]

    def rows(self) -> list[Row]:
        return list(self._rows)

    def set_colors(self, colors: dict[RowState, str]) -> None:
        self._colors = {state: QColor(c) for state, c in colors.items()}
        if self._rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self._rows) - 1, 4))

    # --- Qt -------------------------------------------------------------------------

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: B008, N802
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: B008, N802
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def data(self, index: QModelIndex | QPersistentModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return (
                str(row.position + 1),
                row.title,
                row.artists,
                row.status,
                format_size(row.size),
            )[col]
        if role == Qt.ItemDataRole.ToolTipRole:
            if col == COL_STATUS and row.detail:
                return row.detail
            if row.path is not None:
                return f"{row.path}\nДвойной щелчок — показать в Проводнике"
            return None
        if role == Qt.ItemDataRole.ForegroundRole and col == COL_STATUS:
            return self._colors.get(row.state)
        if role == Qt.ItemDataRole.TextAlignmentRole and col in (COL_NUMBER, COL_SIZE):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None


def _skipped(reason: str | None) -> str:
    if not reason:
        return "Пропущен"
    if reason.startswith("Повтор"):
        return "Пропущен: повтор"
    return f"Пропущен: {reason[:1].lower()}{reason[1:]}"


def _failed(error: str | None) -> str:
    return f"Ошибка: {error}" if error else "Ошибка"
