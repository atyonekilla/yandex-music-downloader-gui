"""Поддельный вход для тестов окна: без сети и без хранилища Windows."""

import threading
from types import SimpleNamespace

from yandex_music_downloader_ui.services.auth import (
    AccountInfo,
    AuthBackend,
    LoginCancelledError,
    LoginCode,
    LoginExpiredError,
    MemoryTokenStore,
    Session,
)
from yandex_music_downloader_ui.services.client import AuthError, ConnectionFailedError

CODE = LoginCode("ABCD-1234", "https://ya.ru/device", 300)


class FakeAuth:
    """``confirm()`` — пользователь подтвердил вход; ``expire()`` — код истёк."""

    def __init__(self, token: str | None = None, plus: bool = True) -> None:
        self.store = MemoryTokenStore(token)
        self.plus = plus
        self.valid_tokens = {"good", "new-token"}
        self.offline = False
        self._confirmed = threading.Event()
        self._expired = threading.Event()
        self.login_cancelled = threading.Event()
        self.connect_calls: list[str] = []
        self.client: object = SimpleNamespace()  # то, что получит окно после входа

    def confirm(self) -> None:
        self._confirmed.set()

    def expire(self) -> None:
        self._expired.set()

    def login(self, on_code, cancel: threading.Event) -> str:
        on_code(CODE)
        while True:
            if cancel.wait(0.01):
                self.login_cancelled.set()
                raise LoginCancelledError()
            if self._confirmed.is_set():
                return "new-token"
            if self._expired.is_set():
                raise LoginExpiredError()

    def connect(self, token: str) -> Session:
        self.connect_calls.append(token)
        if self.offline:
            raise ConnectionFailedError("нет сети")
        if token not in self.valid_tokens:
            raise AuthError("Токен недействителен: войдите заново")
        account = AccountInfo(uid=1, name="Дмитрий К.", login="dima", has_plus=self.plus)
        return Session(token=token, client=self.client, account=account)

    def backend(self) -> AuthBackend:
        return AuthBackend(store=self.store, connect=self.connect, login=self.login)
