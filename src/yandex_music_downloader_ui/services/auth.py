"""Вход в Яндекс и хранение токена.

Токен лежит в «Диспетчере учётных данных» Windows (через ``keyring``) под записью
``yandex-music-downloader-ui``. Он не печатается и не пишется ни в логи, ни в настройки.

Вход — OAuth Device Flow из библиотеки: получаем код, пользователь вводит его на
ya.ru/device, мы опрашиваем сервер. Цикл опроса свой (на публичных
``request_device_code``/``poll_device_token``), чтобы «Отмена» срабатывала сразу,
а не после очередной паузы между опросами.
"""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

import keyring
import keyring.errors
from yandex_music import Client
from yandex_music.exceptions import DeviceAuthError, NetworkError, YandexMusicError

from .client import DEFAULT_TIMEOUT, ConnectionFailedError, create_client

KEYRING_SERVICE = "yandex-music-downloader-ui"
KEYRING_USER = "token"
DEVICE_NAME = "Yandex Music Downloader"


# --- ошибки -------------------------------------------------------------------------


class TokenStorageError(Exception):
    """Хранилище учётных данных Windows недоступно."""


class LoginCancelledError(Exception):
    """Пользователь нажал «Отмена»."""


class LoginExpiredError(Exception):
    """Код истёк, а вход так и не подтвердили."""


class LoginFailedError(Exception):
    """Яндекс отказал во входе (например, вход отклонили на странице)."""


# --- хранилище токена ---------------------------------------------------------------


class TokenStore(Protocol):
    def load(self) -> str | None: ...
    def save(self, token: str) -> None: ...
    def clear(self) -> None: ...


class KeyringTokenStore:
    """Токен в системном хранилище (в Windows — «Диспетчер учётных данных»)."""

    def __init__(self, service: str = KEYRING_SERVICE, user: str = KEYRING_USER) -> None:
        self.service = service
        self.user = user

    def load(self) -> str | None:
        try:
            token = keyring.get_password(self.service, self.user)
        except keyring.errors.KeyringError as exc:
            raise TokenStorageError(str(exc)) from exc
        return token or None

    def save(self, token: str) -> None:
        try:
            keyring.set_password(self.service, self.user, token)
        except keyring.errors.KeyringError as exc:
            raise TokenStorageError(str(exc)) from exc

    def clear(self) -> None:
        try:
            keyring.delete_password(self.service, self.user)
        except keyring.errors.PasswordDeleteError:
            pass  # и так пусто
        except keyring.errors.KeyringError as exc:
            raise TokenStorageError(str(exc)) from exc


class MemoryTokenStore:
    """Токен только в памяти: до закрытия окна. Для тестов и как запасной вариант."""

    def __init__(self, token: str | None = None) -> None:
        self.token = token

    def load(self) -> str | None:
        return self.token

    def save(self, token: str) -> None:
        self.token = token

    def clear(self) -> None:
        self.token = None


# --- аккаунт ------------------------------------------------------------------------


@dataclass(frozen=True)
class AccountInfo:
    uid: int | None
    name: str
    login: str
    has_plus: bool


@dataclass(frozen=True)
class Session:
    """Проверенный вход: токен, готовый клиент и данные аккаунта."""

    token: str = field(repr=False)
    client: Client = field(repr=False)
    account: AccountInfo


def account_info(client: Client) -> AccountInfo:
    """Имя, логин и Плюс из ``client.me`` (заполняется в ``init()``)."""
    me = client.me
    account = me.account if me is not None else None
    if account is None:
        return AccountInfo(uid=None, name="Аккаунт", login="", has_plus=False)
    login = account.login or ""
    name = account.display_name or account.full_name or login or f"uid {account.uid}"
    has_plus = bool(me.plus and me.plus.has_plus)
    return AccountInfo(uid=account.uid, name=name, login=login, has_plus=has_plus)


def connect(token: str) -> Session:
    """Проверяет токен и возвращает вход. ``AuthError`` или ``ConnectionFailedError``."""
    client = create_client(token)
    return Session(token=token.strip(), client=client, account=account_info(client))


# --- вход через ya.ru/device ----------------------------------------------------------


@dataclass(frozen=True)
class LoginCode:
    """Что показать пользователю: код и куда его вводить."""

    user_code: str
    verification_url: str
    expires_in: int


def device_login(
    on_code: Callable[[LoginCode], None],
    cancel: threading.Event,
    client: Client | None = None,
    poll_interval: float | None = None,
) -> str:
    """Ждёт подтверждения входа и возвращает токен.

    ``on_code`` вызывается один раз, как только код получен. ``cancel`` прерывает
    ожидание сразу. Короткие сбои сети во время ожидания не прерывают вход.
    """
    if client is None:
        client = Client()
        client.request.set_timeout(DEFAULT_TIMEOUT)
    try:
        code = client.request_device_code(device_name=DEVICE_NAME)
    except NetworkError as exc:
        raise ConnectionFailedError(f"Нет связи с Яндексом: {exc}") from exc
    except YandexMusicError as exc:
        raise LoginFailedError(f"Яндекс не выдал код: {exc}") from exc

    on_code(LoginCode(code.user_code, code.verification_url, int(code.expires_in)))
    interval = code.interval if poll_interval is None else poll_interval
    deadline = time.monotonic() + code.expires_in
    while True:
        if cancel.wait(max(0.0, interval)):
            raise LoginCancelledError()
        try:
            token = client.poll_device_token(code.device_code)
        except DeviceAuthError as exc:
            text = str(exc)
            if "expired" in text:
                raise LoginExpiredError() from None
            if "access_denied" in text:
                raise LoginFailedError("Вход отклонён на странице Яндекса") from None
            raise LoginFailedError(f"Яндекс отказал во входе: {text}") from None
        except NetworkError:
            token = None  # связь моргнула — спросим ещё раз
        if token is not None:
            return token.access_token
        if time.monotonic() >= deadline:
            raise LoginExpiredError()


# --- всё вместе для окна ----------------------------------------------------------------


@dataclass
class AuthBackend:
    """То, чем окно входит и выходит. В тестах подменяется целиком."""

    store: TokenStore
    connect: Callable[[str], Session] = connect
    login: Callable[[Callable[[LoginCode], None], threading.Event], str] = device_login
