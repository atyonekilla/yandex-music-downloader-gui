"""Создание клиента Яндекс.Музыки.

Повторы при сетевых ошибках здесь не делаем: они в загрузчике, вокруг конкретных
запросов. Внутренности библиотеки не подменяем.
"""

from yandex_music import Client
from yandex_music.exceptions import NetworkError, UnauthorizedError

DEFAULT_TIMEOUT = 20


class AuthError(Exception):
    """Токен не подходит: истёк, отозван или введён с ошибкой."""


class ConnectionFailedError(Exception):
    """Не удалось связаться с Яндекс.Музыкой."""


def create_client(token: str, timeout: float = DEFAULT_TIMEOUT) -> Client:
    """Клиент с проверенным токеном. ``init()`` сразу запрашивает аккаунт."""
    if not token.strip():
        raise AuthError("Токен не указан")
    client = Client(token.strip())
    client.request.set_timeout(timeout)
    try:
        return client.init()
    except UnauthorizedError:
        raise AuthError("Токен недействителен: войдите заново") from None
    except NetworkError as exc:
        raise ConnectionFailedError(f"Не удалось подключиться к Яндекс.Музыке: {exc}") from exc


def current_user_id(client: Client) -> int | None:
    """UID вошедшего пользователя (известен после ``init()``)."""
    me = client.me
    if me is None or me.account is None:
        return None
    return me.account.uid
