"""Главное окно (шаг 4.1): раскладка, кнопки, настройки, барсук. Без сети."""

import base64
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from yandex_music_downloader_ui.gui.app import set_app_user_model_id
from yandex_music_downloader_ui.gui.main_window import DEFAULT_SIZE, MIN_SIZE, MainWindow
from yandex_music_downloader_ui.gui.settings import Settings, load_settings
from yandex_music_downloader_ui.gui.theme import DARK, LIGHT, apply_theme, build_qss


@pytest.fixture
def settings_file(tmp_path: Path) -> Path:
    return tmp_path / "settings.json"


@pytest.fixture
def window(qtbot, settings_file: Path, tmp_path: Path) -> MainWindow:
    w = MainWindow(Settings(folder=str(tmp_path)), settings_file)
    qtbot.addWidget(w)
    w.show()
    return w


@pytest.fixture(autouse=True)
def no_message_boxes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a: shown.append(a[2]))
    return shown


def test_layout(window: MainWindow) -> None:
    assert window.windowTitle() == "Yandex Music Downloader"
    assert (window.width(), window.height()) == DEFAULT_SIZE
    assert (window.minimumWidth(), window.minimumHeight()) == MIN_SIZE
    assert [window.tabs.tabText(i) for i in range(3)] == ["Загрузка", "Незавершённые", "История"]
    headers = [window.track_model.headerData(i, Qt.Orientation.Horizontal) for i in range(5)]
    assert headers == ["#", "Трек", "Исполнитель", "Статус", "Размер"]
    assert [window.quality_combo.itemText(i) for i in range(3)] == [
        "Lossless (FLAC)",
        "Высокое (AAC 256)",
        "Обычное (AAC 192)",
    ]
    assert [window.workers_combo.itemText(i) for i in range(4)] == ["1", "2", "3", "4"]
    assert window.workers_combo.currentText() == "2"
    assert not window.windowIcon().isNull()


def test_button_roles(window: MainWindow) -> None:
    assert window.download_button.property("role") == "primary"
    assert window.cancel_button.property("role") == "danger"
    assert window.retry_button.property("role") == "warning"
    assert window.browse_button.property("role") is None


def test_download_explains_without_login(window: MainWindow, qtbot) -> None:
    assert window.download_button.isEnabled()
    assert not window.cancel_button.isEnabled()  # нечего отменять
    assert not window.retry_button.isVisible()
    qtbot.mouseClick(window.download_button, Qt.MouseButton.LeftButton)
    assert window.link_message.isVisible() and "войдите" in window.link_message.text()


def test_browse_saves_folder(window: MainWindow, settings_file: Path, tmp_path: Path) -> None:
    target = tmp_path / "Музыка"
    window._ask_folder = lambda start: str(target)
    window.browse_button.click()
    assert window.folder_edit.text() == str(target)
    assert load_settings(settings_file).folder == str(target)


def test_browse_cancel_keeps_folder(window: MainWindow, settings_file: Path) -> None:
    before = window.folder_edit.text()
    window._ask_folder = lambda start: ""
    window.browse_button.click()
    assert window.folder_edit.text() == before
    assert not settings_file.exists()


def test_quality_and_workers_saved(window: MainWindow, settings_file: Path) -> None:
    window.quality_combo.setCurrentIndex(1)
    window.workers_combo.setCurrentIndex(3)
    saved = load_settings(settings_file)
    assert (saved.quality, saved.workers) == ("hq", 4)


def test_settings_restored_on_start(qtbot, settings_file: Path, tmp_path: Path) -> None:
    w = MainWindow(Settings(folder=str(tmp_path), quality="nq", workers=3), settings_file)
    qtbot.addWidget(w)
    assert w.quality_combo.currentData() == "nq"
    assert w.workers_combo.currentText() == "3"
    assert w.folder_edit.text() == str(tmp_path)


def test_geometry_saved_on_close_and_restored(qtbot, settings_file: Path, tmp_path: Path) -> None:
    w = MainWindow(Settings(folder=str(tmp_path)), settings_file)
    qtbot.addWidget(w)
    w.show()
    # Виртуальный экран тестов — 800×600, размер берём такой, чтобы влез.
    w.resize(780, 560)
    w.close()
    saved = load_settings(settings_file)
    assert saved.window_geometry and base64.b64decode(saved.window_geometry)

    w2 = MainWindow(saved, settings_file)
    qtbot.addWidget(w2)
    assert (w2.width(), w2.height()) == (780, 560)


def test_geometry_off_screen_comes_back(qtbot, settings_file: Path, tmp_path: Path) -> None:
    """Окно было на отключённом мониторе — откроется на том, что есть."""
    w = MainWindow(Settings(folder=str(tmp_path)), settings_file)
    qtbot.addWidget(w)
    w.show()
    w.resize(700, 500)
    w.move(5000, 3000)
    w.close()
    w2 = MainWindow(load_settings(settings_file), settings_file)
    qtbot.addWidget(w2)
    screen = QApplication.primaryScreen().availableGeometry()
    assert screen.intersects(w2.frameGeometry())


def test_app_user_model_id() -> None:
    assert set_app_user_model_id() is (sys.platform == "win32")


def test_no_temporary_menu(window: MainWindow) -> None:
    assert window.menuBar().actions() == []


def test_qss_for_both_themes() -> None:
    for colors in (LIGHT, DARK):
        qss = build_qss(colors)
        for selector in ('[role="primary"]', '[role="danger"]', '[role="warning"]', ":hover"):
            assert selector in qss
        assert colors.accent in qss


def test_apply_theme(qapp: QApplication) -> None:
    colors = apply_theme(qapp)
    assert colors in (LIGHT, DARK)
    # Со стилями Qt оборачивает Fusion в QStyleSheetStyle, поэтому проверяем результат:
    # палитра и таблица стилей применены.
    from PySide6.QtGui import QPalette

    assert qapp.palette().color(QPalette.ColorRole.Window).name().upper() == colors.window
    assert colors.accent in qapp.styleSheet()
