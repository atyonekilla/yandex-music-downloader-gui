"""Аккаунт в шапке (шаг 4.2): запуск с токеном, вход, выход, без Плюса, без сети."""

from pathlib import Path

from fake_auth import CODE, FakeAuth
from PySide6.QtCore import Qt

from yandex_music_downloader_ui.gui.main_window import NO_PLUS_HINT, MainWindow
from yandex_music_downloader_ui.gui.settings import Settings
from yandex_music_downloader_ui.services.auth import TokenStorageError


def make_window(qtbot, tmp_path: Path, fake: FakeAuth) -> MainWindow:
    w = MainWindow(Settings(folder=str(tmp_path)), tmp_path / "settings.json", fake.backend())
    qtbot.addWidget(w)
    w.show()
    return w


def lossless_tooltip(w: MainWindow) -> str:
    return w.quality_combo.model().item(0).toolTip()


def test_no_token_shows_login(qtbot, tmp_path: Path) -> None:
    fake = FakeAuth()
    w = make_window(qtbot, tmp_path, fake)
    assert w.account_button.text() == "Войти" and w.account_button.menu() is None
    assert not w.account_note.isVisible() and fake.connect_calls == []


def test_saved_token_checked_on_start(qtbot, tmp_path: Path) -> None:
    fake = FakeAuth(token="good")
    w = make_window(qtbot, tmp_path, fake)
    assert w.account_button.text() == "Проверка входа…" and not w.account_button.isEnabled()
    qtbot.waitUntil(lambda: w.session is not None)
    assert w.account_button.text() == "Дмитрий К. · Плюс" and w.account_button.isEnabled()
    assert w.account_button.menu() is w.account_menu
    assert w.account_info_action.text() == "Дмитрий К. (dima)"
    assert w.account_plus_action.text() == "Плюс: есть"
    assert not w.account_note.isVisible() and lossless_tooltip(w) == ""


def test_invalid_token_is_forgotten(qtbot, tmp_path: Path) -> None:
    fake = FakeAuth(token="revoked")
    w = make_window(qtbot, tmp_path, fake)
    qtbot.waitUntil(lambda: w.account_button.text() == "Войти")
    assert fake.store.load() is None
    assert w.account_note.isVisible() and "устарел" in w.account_note.text()


def test_offline_keeps_token_and_retries(qtbot, tmp_path: Path) -> None:
    fake = FakeAuth(token="good")
    fake.offline = True
    w = make_window(qtbot, tmp_path, fake)
    qtbot.waitUntil(lambda: w.account_button.text() == "Нет связи ↻")
    assert fake.store.load() == "good" and w.session is None
    fake.offline = False
    qtbot.mouseClick(w.account_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: w.session is not None)
    assert fake.connect_calls == ["good", "good"]


def test_login_saves_token(qtbot, tmp_path: Path) -> None:
    fake = FakeAuth()
    w = make_window(qtbot, tmp_path, fake)
    qtbot.mouseClick(w.account_button, Qt.MouseButton.LeftButton)
    dialog = w.login_dialog
    assert dialog is not None and dialog.isVisible()
    qtbot.waitUntil(lambda: dialog.code_label.text() == CODE.user_code)
    fake.confirm()
    qtbot.waitUntil(lambda: w.session is not None)
    assert fake.store.load() == "new-token"
    assert w.account_button.text() == "Дмитрий К. · Плюс"
    qtbot.waitUntil(lambda: w.login_dialog is None)


def test_login_cancel_changes_nothing(qtbot, tmp_path: Path) -> None:
    fake = FakeAuth()
    w = make_window(qtbot, tmp_path, fake)
    w.show_login()
    qtbot.waitUntil(lambda: w.login_dialog.code_label.text() == CODE.user_code)
    w.login_dialog.cancel_button.click()
    qtbot.waitUntil(fake.login_cancelled.is_set)
    assert w.session is None and fake.store.load() is None
    assert w.account_button.text() == "Войти"


def test_logout_clears_store(qtbot, tmp_path: Path) -> None:
    fake = FakeAuth(token="good")
    w = make_window(qtbot, tmp_path, fake)
    qtbot.waitUntil(lambda: w.session is not None)
    w.logout_action.trigger()
    assert w.session is None and fake.store.load() is None
    assert w.account_button.text() == "Войти" and w.account_button.menu() is None


def test_without_plus(qtbot, tmp_path: Path) -> None:
    fake = FakeAuth(token="good", plus=False)
    w = make_window(qtbot, tmp_path, fake)
    qtbot.waitUntil(lambda: w.session is not None)
    assert w.account_button.text() == "Дмитрий К."
    assert w.account_note.isVisible() and w.account_note.text() == "Без Плюса"
    assert w.account_plus_action.text() == "Плюс: нет — FLAC недоступен"
    assert lossless_tooltip(w) == NO_PLUS_HINT
    w.logout_action.trigger()
    assert not w.account_note.isVisible() and lossless_tooltip(w) == ""


class BrokenStore:
    def load(self):
        raise TokenStorageError("заблокировано")

    def save(self, token):
        raise TokenStorageError("заблокировано")

    def clear(self):
        raise TokenStorageError("заблокировано")


def test_storage_unavailable(qtbot, tmp_path: Path) -> None:
    fake = FakeAuth()
    fake.store = BrokenStore()
    w = make_window(qtbot, tmp_path, fake)
    assert w.account_note.isVisible() and "недоступно" in w.account_note.text()
    w.show_login()
    qtbot.waitUntil(lambda: w.login_dialog.code_label.text() == CODE.user_code)
    fake.confirm()
    qtbot.waitUntil(lambda: w.session is not None)
    # вход работает до закрытия окна, но пользователь знает, что он не сохранён
    assert "не сохранён" in w.account_note.text()


def test_close_during_login_does_not_hang(qtbot, tmp_path: Path) -> None:
    fake = FakeAuth()
    w = make_window(qtbot, tmp_path, fake)
    w.show_login()
    qtbot.waitUntil(lambda: w.login_dialog.code_label.text() == CODE.user_code)
    w.close()  # ждёт фоновые задачи; вход по коду прерывается сразу
    assert fake.login_cancelled.is_set()
