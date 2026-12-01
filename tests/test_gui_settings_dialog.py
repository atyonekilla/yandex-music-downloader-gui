"""Окно настроек (шаг 4.6): шаблоны путей, пример, облачко, сохранение из окна."""

import json
from pathlib import Path

import pytest
from fake_auth import FakeAuth
from PySide6.QtCore import Qt

from yandex_music_downloader_ui.core.paths import (
    DEFAULT_ALBUM_TEMPLATE,
    DEFAULT_PLAYLIST_TEMPLATE,
)
from yandex_music_downloader_ui.gui import settings_dialog as dialog_module
from yandex_music_downloader_ui.gui.main_window import MainWindow
from yandex_music_downloader_ui.gui.settings import Settings
from yandex_music_downloader_ui.gui.settings_dialog import (
    SAMPLE_ALBUM,
    SettingsDialog,
    example_path,
)


@pytest.fixture
def dialog(qtbot, tmp_path: Path) -> SettingsDialog:
    d = SettingsDialog(Settings(folder=str(tmp_path)), r"C:\Music", tmp_path / "app")
    d.opened: list[Path] = []
    d.open_folder = d.opened.append
    qtbot.addWidget(d)
    d.show()
    return d


def test_examples_for_defaults(dialog: SettingsDialog) -> None:
    album = dialog.album.example.full_text
    playlist = dialog.playlist.example.full_text
    assert album == r"C:\Music\The White Stripes\Elephant\01 - Seven Nation Army.flac"
    assert playlist == r"C:\Music\Мне нравится\The White Stripes - Seven Nation Army.flac"
    assert dialog.save_button.isEnabled() and dialog.album.message.isHidden()


def test_example_follows_typing(dialog: SettingsDialog) -> None:
    dialog.album.edit.setText("{year}/{album}/{title}")
    assert dialog.album.example.full_text.endswith(r"2003\Elephant\Seven Nation Army.flac")


def test_bad_template_blocks_save(dialog: SettingsDialog) -> None:
    dialog.album.edit.setText("{titel}")
    assert not dialog.save_button.isEnabled()
    assert dialog.album.message.text().startswith("Неизвестные поля: titel")
    assert dialog.album.message.property("tone") == "error"
    assert dialog.album.edit.property("error") is True
    assert dialog.album.example_row.isHidden()
    dialog.accept()  # даже Enter не сохраняет
    assert dialog.result() == 0 and dialog.isVisible()

    dialog.album.edit.setText("Все в одну")
    assert "нет ни одного поля" in dialog.album.message.text()

    dialog.album.default_button.click()
    assert dialog.album.edit.text() == DEFAULT_ALBUM_TEMPLATE
    assert dialog.save_button.isEnabled() and dialog.album.edit.property("error") is False


def test_long_path_warning(dialog: SettingsDialog, monkeypatch) -> None:
    monkeypatch.setattr(dialog_module, "default_max_path", lambda: 40)
    dialog.album.refresh()
    assert "длиннее 40 символов" in dialog.album.message.text()
    assert dialog.album.message.property("tone") == "hint"
    assert dialog.save_button.isEnabled()  # предупреждение, а не ошибка


def test_insert_field_at_cursor(qtbot, dialog: SettingsDialog) -> None:
    assert dialog.fields_box.isHidden()
    dialog.fields_button.click()
    assert not dialog.fields_box.isHidden() and dialog.fields_button.text() == "Поля ▾"

    edit = dialog.playlist.edit
    edit.setFocus()
    qtbot.waitUntil(edit.hasFocus)
    edit.setText("{playlist}/{title}")
    edit.setCursorPosition(len("{playlist}/"))
    dialog.field_buttons["number_padded"].click()
    assert edit.text() == "{playlist}/{number_padded}{title}"
    assert dialog.album.edit.text() == DEFAULT_ALBUM_TEMPLATE


def test_values_and_bubble(dialog: SettingsDialog) -> None:
    assert dialog.bubble_buttons["icon"].isChecked()
    dialog.bubble_buttons["both"].click()
    dialog.album.edit.setText("  {album}/{title}  ")
    values = dialog.values()
    assert values.album_template == "{album}/{title}"
    assert values.playlist_template == DEFAULT_PLAYLIST_TEMPLATE
    assert values.bubble_mode == "both"


def test_open_app_folder(dialog: SettingsDialog, tmp_path: Path) -> None:
    dialog.open_app_dir_button.click()
    assert dialog.opened == [tmp_path / "app"]


def test_example_path_disc_number() -> None:
    from dataclasses import replace

    two_discs = replace(SAMPLE_ALBUM, disc=2, disc_count=2, number=5)
    assert example_path("{album}/{number_padded} - {title}", "M", two_discs).name == (
        "2.05 - Seven Nation Army.flac"
    )


# --- из главного окна ------------------------------------------------------------------------


def make_window(qtbot, tmp_path: Path) -> MainWindow:
    w = MainWindow(
        Settings(folder=str(tmp_path / "Музыка")), tmp_path / "s.json", FakeAuth().backend()
    )
    qtbot.addWidget(w)
    w.show()
    return w


def test_window_saves_settings(qtbot, tmp_path: Path) -> None:
    w = make_window(qtbot, tmp_path)
    qtbot.mouseClick(w.settings_button, Qt.MouseButton.LeftButton)
    d = w.settings_dialog
    assert d is not None and d.isVisible()
    assert str(tmp_path / "Музыка") in d.album.example.full_text  # папка из поля окна
    w.open_settings()
    assert w.settings_dialog is d  # второе окно не открывается

    d.album.edit.setText("{album_artist}/{year} - {album}/{number_padded} {title}")
    d.bubble_buttons["text"].click()
    d.save_button.click()
    qtbot.waitUntil(lambda: w.settings_dialog is None)
    assert w.settings.album_template == "{album_artist}/{year} - {album}/{number_padded} {title}"
    assert w.settings.bubble_mode == "text" and w.progress._mode == "text"
    saved = json.loads((tmp_path / "s.json").read_text(encoding="utf-8"))
    assert saved["album_template"] == w.settings.album_template
    assert saved["bubble_mode"] == "text"


def test_window_cancel_changes_nothing(qtbot, tmp_path: Path) -> None:
    w = make_window(qtbot, tmp_path)
    w.open_settings()
    d = w.settings_dialog
    d.album.edit.setText("{title}")
    d.bubble_buttons["both"].click()
    d.cancel_button.click()
    qtbot.waitUntil(lambda: w.settings_dialog is None)
    assert w.settings.album_template == DEFAULT_ALBUM_TEMPLATE
    assert w.settings.bubble_mode == "icon"
    assert not (tmp_path / "s.json").exists()
