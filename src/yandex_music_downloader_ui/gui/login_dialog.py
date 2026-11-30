"""Окно входа: код для ya.ru/device, обратный отсчёт и запасной ручной ввод токена.

Само окно ничего не сохраняет: после успешного входа в ``session`` лежит
проверенный вход, а сохраняет его главное окно.
"""

import time

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..services.auth import (
    AuthBackend,
    LoginCancelledError,
    LoginCode,
    LoginExpiredError,
    LoginFailedError,
    Session,
)
from ..services.client import AuthError, ConnectionFailedError
from .workers import Task, TaskRunner

TITLE = "Вход в Яндекс"


class LoginDialog(QDialog):
    def __init__(self, auth: AuthBackend, runner: TaskRunner, parent: QWidget | None = None):
        super().__init__(parent)
        self.auth = auth
        self.runner = runner
        self.session: Session | None = None
        self._task: Task | None = None
        self._code: LoginCode | None = None
        self._deadline = 0.0
        self.setWindowTitle(TITLE)
        self.setModal(True)
        self.setMinimumWidth(420)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 18)
        lay.setSpacing(10)
        lay.addWidget(
            QLabel("Откройте страницу Яндекса и введите код:", objectName="muted", wordWrap=True)
        )
        self.code_label = QLabel("· · · ·", objectName="loginCode")
        self.code_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.code_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.code_label)

        buttons = QHBoxLayout()
        self.open_button = QPushButton("Открыть ya.ru/device")
        self.open_button.setProperty("role", "primary")
        self.open_button.clicked.connect(self._open_page)
        self.copy_button = QPushButton("Скопировать код")
        self.copy_button.clicked.connect(self._copy_code)
        buttons.addWidget(self.open_button, 1)
        buttons.addWidget(self.copy_button, 1)
        lay.addLayout(buttons)

        self.status_label = QLabel("Получаю код…", objectName="muted", wordWrap=True)
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.status_label)
        self.retry_button = QPushButton("Получить новый код")
        self.retry_button.clicked.connect(self.start)
        self.retry_button.hide()
        lay.addWidget(self.retry_button)

        self.other_button = QPushButton("Другие способы ▸", objectName="linkButton")
        self.other_button.setFlat(True)
        self.other_button.clicked.connect(self._toggle_token_box)
        lay.addWidget(self.other_button, 0, Qt.AlignmentFlag.AlignLeft)
        lay.addWidget(self._build_token_box())

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.cancel_button = QPushButton("Отмена")
        self.cancel_button.clicked.connect(self.reject)
        bottom.addWidget(self.cancel_button)
        lay.addLayout(bottom)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._set_code_buttons(False)

    def _build_token_box(self) -> QWidget:
        self.token_box = QWidget()
        lay = QVBoxLayout(self.token_box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(
            QLabel(
                "Если вход по коду не работает, вставьте OAuth-токен Яндекс.Музыки:",
                objectName="muted",
                wordWrap=True,
            )
        )
        row = QHBoxLayout()
        self.token_edit = QLineEdit()
        self.token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.token_edit.setPlaceholderText("Токен")
        self.token_edit.returnPressed.connect(self._token_login)
        self.token_button = QPushButton("Войти по токену")
        self.token_button.clicked.connect(self._token_login)
        row.addWidget(self.token_edit, 1)
        row.addWidget(self.token_button)
        lay.addLayout(row)
        self.token_error = QLabel("", objectName="loginError", wordWrap=True)
        self.token_error.hide()
        lay.addWidget(self.token_error)
        self.token_box.hide()
        return self.token_box

    # --- вход по коду ---------------------------------------------------------------

    def start(self) -> None:
        """Запрашивает код и ждёт подтверждения. Повторный вызов начинает заново."""
        self._stop_task()
        self._code = None
        self.code_label.setText("· · · ·")
        self.status_label.setText("Получаю код…")
        self.retry_button.hide()
        self._set_code_buttons(False)

        def work(task: Task) -> Session:
            token = self.auth.login(task.report, task.cancel_event)
            return self.auth.connect(token)

        self._task = self._run(work, self._code_failed, on_progress=self._code_received)

    def _code_received(self, code: LoginCode) -> None:
        self._code = code
        self.code_label.setText(code.user_code)
        host = code.verification_url.removeprefix("https://").removeprefix("http://")
        self.open_button.setText(f"Открыть {host.rstrip('/')}")
        self._set_code_buttons(True)
        self._deadline = time.monotonic() + code.expires_in
        self._tick()
        self._timer.start()

    def _tick(self) -> None:
        left = max(0, int(self._deadline - time.monotonic() + 0.999))
        if left == 0:
            self._timer.stop()
            self.status_label.setText("Код истёк")
            return
        self.status_label.setText(f"Жду подтверждения… осталось {left // 60}:{left % 60:02d}")

    def _code_failed(self, exc: Exception) -> None:
        self._timer.stop()
        if isinstance(exc, LoginCancelledError):
            return
        if isinstance(exc, LoginExpiredError):
            text = "Код истёк, а вход так и не подтвердили."
        elif isinstance(exc, ConnectionFailedError):
            text = "Нет связи с Яндексом. Проверьте интернет."
        elif isinstance(exc, LoginFailedError | AuthError):
            text = str(exc)
        else:
            text = f"Не получилось войти: {exc}"
        self.status_label.setText(text)
        self.retry_button.setText(
            "Получить новый код" if isinstance(exc, LoginExpiredError) else "Повторить"
        )
        self.retry_button.show()
        self._set_code_buttons(False)

    def _set_code_buttons(self, enabled: bool) -> None:
        self.open_button.setEnabled(enabled)
        self.copy_button.setEnabled(enabled)

    def _open_page(self) -> None:
        if self._code is not None:
            self.open_url(self._code.verification_url)

    def open_url(self, url: str) -> None:
        """Отдельный метод, чтобы в тестах не открывать браузер."""
        QDesktopServices.openUrl(QUrl(url))

    def _copy_code(self) -> None:
        if self._code is not None:
            QGuiApplication.clipboard().setText(self._code.user_code)
            self.status_label.setText("Код скопирован. Жду подтверждения…")

    # --- ручной токен ------------------------------------------------------------------

    def _toggle_token_box(self) -> None:
        visible = not self.token_box.isVisible()
        self.token_box.setVisible(visible)
        self.other_button.setText("Другие способы ▾" if visible else "Другие способы ▸")
        if visible:
            self.token_edit.setFocus()
        self.adjustSize()

    def _token_login(self) -> None:
        token = self.token_edit.text().strip()
        if not token:
            self.token_error.setText("Вставьте токен")
            self.token_error.show()
            return
        self._stop_task()  # вход по коду больше не нужен
        self._timer.stop()
        self.status_label.setText("Проверяю токен…")
        self.token_button.setEnabled(False)
        self.token_error.hide()
        self._task = self._run(lambda _task: self.auth.connect(token), self._token_failed)

    def _token_failed(self, exc: Exception) -> None:
        self.token_button.setEnabled(True)
        if isinstance(exc, AuthError):
            text = "Токен не подходит: проверьте, что скопировали его целиком."
        elif isinstance(exc, ConnectionFailedError):
            text = "Нет связи с Яндексом. Проверьте интернет."
        else:
            text = f"Не получилось войти: {exc}"
        self.token_error.setText(text)
        self.token_error.show()
        self.status_label.setText("Вход по коду остановлен")
        self.retry_button.setText("Получить новый код")
        self.retry_button.show()

    # --- общее ------------------------------------------------------------------------

    def _run(self, fn, on_failed, on_progress=None) -> Task:
        """Запуск задачи; ответы от устаревших задач (после «Повторить») игнорируются."""
        holder: list[Task] = []

        def current() -> bool:
            return bool(holder) and holder[0] is self._task

        task = self.runner.start(
            fn,
            on_done=lambda s: current() and self._succeeded(s),
            on_failed=lambda e: current() and on_failed(e),
            on_progress=(lambda v: current() and on_progress(v)) if on_progress else None,
        )
        holder.append(task)
        return task

    def _succeeded(self, session: Session) -> None:
        self._timer.stop()
        self.session = session
        self.accept()

    def _stop_task(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    def done(self, result: int) -> None:  # закрытие любым способом
        self._timer.stop()
        self._stop_task()
        super().done(result)
