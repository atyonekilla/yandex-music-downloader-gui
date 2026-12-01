"""Окно настроек (⚙): шаблоны путей с проверкой и примером, облачко барсука.

Папка и потоки — в главном окне (там же и запоминаются), здесь их нет.
Окно ничего не сохраняет само: по «Сохранить» окно-хозяин берёт ``values()``.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from ..core.paths import (
    DEFAULT_ALBUM_TEMPLATE,
    DEFAULT_PLAYLIST_TEMPLATE,
    TemplateError,
    TrackMeta,
    build_path,
    with_extension,
)
from ..services.jobs import default_max_path
from .jobs_view import ElidedLabel
from .settings import BUBBLE_MODES, Settings

FIELD_HELP = (
    ("title", "название трека (с версией)"),
    ("artists", "все исполнители через запятую"),
    ("artist", "первый исполнитель"),
    ("album_artist", "исполнитель альбома"),
    ("album", "альбом"),
    ("year", "год"),
    ("number", "номер трека: 1"),
    ("number_padded", "номер с нулём: 01"),
    ("disc", "номер диска: 1"),
    ("disc_padded", "номер диска с нулём: 01"),
    ("playlist", "название плейлиста"),
    ("track_id", "ID трека в Яндексе"),
    ("album_id", "ID альбома"),
    ("artist_id", "ID исполнителя"),
)
DISC_NOTE = "Если в альбоме несколько дисков, а в шаблоне нет {disc}, номер трека станет «2.05»."
APPLIES_NOTE = "Новые шаблоны действуют на новые загрузки; начатые задания докачиваются по старым."
BUBBLE_LABELS = {"icon": "значок", "text": "текст", "both": "оба"}

SAMPLE_ALBUM = TrackMeta(
    title="Seven Nation Army",
    artists=("The White Stripes",),
    album="Elephant",
    album_artists=("The White Stripes",),
    year=2003,
    number=1,
    disc=1,
    max_number=14,
    track_id="1710811",
    album_id="297567",
    artist_id="41191",
)
SAMPLE_PLAYLIST = TrackMeta(**{**SAMPLE_ALBUM.__dict__, "playlist": "Мне нравится"})


@dataclass(frozen=True)
class SettingsValues:
    album_template: str
    playlist_template: str
    bubble_mode: str

    def apply_to(self, settings: Settings) -> None:
        settings.album_template = self.album_template
        settings.playlist_template = self.playlist_template
        settings.bubble_mode = self.bubble_mode


def example_path(template: str, folder: str, meta: TrackMeta) -> Path:
    """Как ляжет файл-пример. Бросает TemplateError для плохого шаблона."""
    return Path(folder) / with_extension(build_path(template, meta), ".flac")


class TemplateField(QWidget):
    """Поле шаблона: строка ввода, «По умолчанию», ошибка или пример под ним."""

    def __init__(self, caption: str, template: str, default: str, meta: TrackMeta) -> None:
        super().__init__()
        self.default = default
        self.meta = meta
        self.folder = ""
        self.valid = True
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        lay.addWidget(QLabel(caption, objectName="muted"))
        row = QHBoxLayout()
        self.edit = QLineEdit(template, objectName="templateEdit")
        self.default_button = QPushButton("По умолчанию", objectName="linkButton")
        self.default_button.setToolTip(default)
        self.default_button.clicked.connect(lambda: self.edit.setText(self.default))
        row.addWidget(self.edit, 1)
        row.addWidget(self.default_button)
        lay.addLayout(row)
        # «Пример:» отдельно: обрезается только путь, и только слева.
        self.example_row = QWidget()
        example_lay = QHBoxLayout(self.example_row)
        example_lay.setContentsMargins(0, 0, 0, 0)
        example_lay.setSpacing(6)
        example_lay.addWidget(QLabel("Пример:", objectName="muted"))
        self.example = _left_elided("", "templateExample")
        example_lay.addWidget(self.example, 1)
        self.message = QLabel("", objectName="linkMessage", wordWrap=True)
        lay.addWidget(self.example_row)
        lay.addWidget(self.message)
        self.edit.textChanged.connect(self.refresh)

    @property
    def template(self) -> str:
        return self.edit.text().strip()

    def set_folder(self, folder: str) -> None:
        self.folder = folder
        self.refresh()

    def refresh(self) -> None:
        try:
            path = example_path(self.template, self.folder, self.meta)
        except TemplateError as exc:
            self.valid = False
            self._show(None, str(exc), "error")
            return
        self.valid = True
        limit = default_max_path()
        warning = ""
        if len(str(path)) > limit:
            warning = f"Путь длиннее {limit} символов — имена файлов будут укорочены"
        self._show(path, warning, "hint")

    def _show(self, path: Path | None, message: str, tone: str) -> None:
        self.example.set_full_text(str(path) if path else "")
        self.example.setToolTip(str(path) if path else "")
        self.example_row.setVisible(path is not None)
        self.message.setText(message)
        self.message.setVisible(bool(message))
        _set_style_property(self.message, "tone", tone if message else "")
        _set_style_property(self.edit, "error", tone == "error" and bool(message))


class SettingsDialog(QDialog):
    def __init__(
        self, settings: Settings, folder: str, app_dir: Path, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Настройки")
        self.setMinimumWidth(680)
        self.app_dir = app_dir
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(10)

        root.addWidget(QLabel("Пути к файлам", objectName="sectionTitle"))
        self.album = TemplateField(
            "Альбомы, треки, артисты", settings.album_template, DEFAULT_ALBUM_TEMPLATE,
            SAMPLE_ALBUM,
        )  # fmt: skip
        self.playlist = TemplateField(
            "Плейлисты и «Мне нравится»", settings.playlist_template, DEFAULT_PLAYLIST_TEMPLATE,
            SAMPLE_PLAYLIST,
        )  # fmt: skip
        root.addWidget(self.album)
        root.addWidget(self.playlist)
        self._last_edit = self.album.edit
        for field in (self.album, self.playlist):
            field.edit.installEventFilter(self)
            field.edit.textChanged.connect(self._update_save)
            field.set_folder(folder)

        self.fields_button = QPushButton("Поля ▸", objectName="linkButton")
        self.fields_button.setToolTip("Щелчок по полю вставляет его туда, где курсор")
        self.fields_button.clicked.connect(self._toggle_fields)
        root.addWidget(self.fields_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.fields_box = QWidget()
        grid = QGridLayout(self.fields_box)
        grid.setContentsMargins(12, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(1)
        self.field_buttons: dict[str, QPushButton] = {}
        half = (len(FIELD_HELP) + 1) // 2
        for i, (name, help_text) in enumerate(FIELD_HELP):
            button = QPushButton(f"{{{name}}}", objectName="fieldButton")
            button.setToolTip(f"Вставить {{{name}}}")
            button.clicked.connect(lambda _=False, n=name: self.insert_field(n))
            self.field_buttons[name] = button
            col = 0 if i < half else 2
            grid.addWidget(button, i % half, col, Qt.AlignmentFlag.AlignLeft)
            grid.addWidget(QLabel(help_text, objectName="muted"), i % half, col + 1)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        note = QLabel(DISC_NOTE, objectName="muted", wordWrap=True)
        grid.addWidget(note, half, 0, 1, 4)
        self.fields_box.hide()
        root.addWidget(self.fields_box)
        root.addWidget(QLabel(APPLIES_NOTE, objectName="muted", wordWrap=True))

        root.addSpacing(6)
        root.addWidget(QLabel("Барсук", objectName="sectionTitle"))
        bubble_row = QHBoxLayout()
        bubble_row.addWidget(QLabel("Облачко над барсуком:"))
        self.bubble_group = QButtonGroup(self)
        self.bubble_buttons: dict[str, QRadioButton] = {}
        for mode in BUBBLE_MODES:
            radio = QRadioButton(BUBBLE_LABELS[mode])
            radio.setChecked(mode == settings.bubble_mode)
            self.bubble_group.addButton(radio)
            self.bubble_buttons[mode] = radio
            bubble_row.addWidget(radio)
        bubble_row.addStretch(1)
        root.addLayout(bubble_row)

        root.addSpacing(6)
        files_row = QHBoxLayout()
        files_row.addWidget(QLabel("Файлы программы:", objectName="muted"))
        files_label = _left_elided(str(app_dir), "muted")
        files_label.setToolTip(f"{app_dir}\nЗдесь settings.json и база заданий jobs.sqlite")
        self.open_app_dir_button = QPushButton("Открыть папку", objectName="openAppDir")
        self.open_app_dir_button.clicked.connect(lambda: self.open_folder(self.app_dir))
        files_row.addWidget(files_label, 1)
        files_row.addWidget(self.open_app_dir_button)
        root.addLayout(files_row)

        root.addSpacing(4)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.save_button = QPushButton("Сохранить", objectName="saveButton")
        self.save_button.setProperty("role", "primary")
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self.accept)
        self.cancel_button = QPushButton("Отмена", objectName="cancelSettings")
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.save_button)
        buttons.addWidget(self.cancel_button)
        root.addLayout(buttons)
        self._update_save()

    # --- действия -------------------------------------------------------------------

    def values(self) -> SettingsValues:
        mode = next(m for m, b in self.bubble_buttons.items() if b.isChecked())
        return SettingsValues(self.album.template, self.playlist.template, mode)

    def insert_field(self, name: str) -> None:
        edit = self._last_edit
        edit.insert(f"{{{name}}}")
        edit.setFocus()

    def open_folder(self, path: Path) -> None:
        """Отдельный метод, чтобы в тестах не открывать Проводник."""
        path.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(path)  # noqa: S606 — своя папка программы
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def accept(self) -> None:
        if self.album.valid and self.playlist.valid:
            super().accept()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 — имя Qt
        if event.type() == QEvent.Type.FocusIn and isinstance(watched, QLineEdit):
            self._last_edit = watched
        return super().eventFilter(watched, event)

    def _toggle_fields(self) -> None:
        show = self.fields_box.isHidden()
        self.fields_box.setVisible(show)
        self.fields_button.setText("Поля ▾" if show else "Поля ▸")
        self.adjustSize()

    def _update_save(self) -> None:
        self.save_button.setEnabled(self.album.valid and self.playlist.valid)


def _left_elided(text: str, object_name: str) -> ElidedLabel:
    label = ElidedLabel(text)
    label.setObjectName(object_name)
    label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    return label


def _set_style_property(widget: QWidget, name: str, value) -> None:
    if widget.property(name) == value:
        return
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
