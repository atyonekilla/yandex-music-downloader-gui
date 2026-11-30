"""Окно входа: код, отсчёт, отмена, истёкший код и ручной токен. Без сети."""

import pytest
from fake_auth import CODE, FakeAuth
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog

from yandex_music_downloader_ui.gui.login_dialog import LoginDialog
from yandex_music_downloader_ui.gui.workers import TaskRunner


@pytest.fixture
def fake() -> FakeAuth:
    return FakeAuth()


@pytest.fixture
def dialog(qtbot, fake: FakeAuth):
    runner = TaskRunner()
    d = LoginDialog(fake.backend(), runner)
    qtbot.addWidget(d)
    d.opened: list[str] = []
    d.open_url = d.opened.append
    d.show()
    d.start()
    qtbot.waitUntil(lambda: d.code_label.text() == CODE.user_code)
    yield d
    d.reject()
    runner.shutdown(2000)


def test_code_shown_with_countdown(dialog: LoginDialog) -> None:
    assert dialog.open_button.isEnabled() and dialog.copy_button.isEnabled()
    assert dialog.open_button.text() == "Открыть ya.ru/device"
    assert "осталось 5:00" in dialog.status_label.text()
    assert not dialog.token_box.isVisible()


def test_open_and_copy(dialog: LoginDialog) -> None:
    dialog.open_button.click()
    assert dialog.opened == ["https://ya.ru/device"]
    dialog.copy_button.click()
    assert QGuiApplication.clipboard().text() == "ABCD-1234"


def test_confirm_accepts_with_session(dialog: LoginDialog, fake: FakeAuth, qtbot) -> None:
    fake.confirm()
    qtbot.waitUntil(lambda: dialog.result() == QDialog.DialogCode.Accepted)
    assert dialog.session.token == "new-token"
    assert dialog.session.account.name == "Дмитрий К."


def test_cancel_stops_waiting(dialog: LoginDialog, fake: FakeAuth, qtbot) -> None:
    dialog.cancel_button.click()
    assert dialog.result() == QDialog.DialogCode.Rejected
    qtbot.waitUntil(fake.login_cancelled.is_set)
    assert dialog.session is None


def test_expired_code_offers_new_one(dialog: LoginDialog, fake: FakeAuth, qtbot) -> None:
    fake.expire()
    qtbot.waitUntil(dialog.retry_button.isVisible)
    assert "истёк" in dialog.status_label.text()
    assert dialog.retry_button.text() == "Получить новый код"
    assert not dialog.open_button.isEnabled()
    fake._expired.clear()
    dialog.retry_button.click()
    qtbot.waitUntil(lambda: "осталось" in dialog.status_label.text())
    assert not dialog.retry_button.isVisible()


def test_manual_token(dialog: LoginDialog, fake: FakeAuth, qtbot) -> None:
    dialog.other_button.click()
    assert dialog.token_box.isVisible()
    dialog.token_button.click()
    assert dialog.token_error.text() == "Вставьте токен"

    dialog.token_edit.setText("bad")
    dialog.token_button.click()
    qtbot.waitUntil(dialog.token_error.isVisible)
    qtbot.waitUntil(lambda: "не подходит" in dialog.token_error.text())
    assert fake.login_cancelled.is_set()  # вход по коду остановлен

    dialog.token_edit.setText("  good ")
    dialog.token_button.click()
    qtbot.waitUntil(lambda: dialog.result() == QDialog.DialogCode.Accepted)
    assert dialog.session.token == "good"
