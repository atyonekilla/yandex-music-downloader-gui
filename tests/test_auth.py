"""Хранение токена и вход через ya.ru/device — без сети и без настоящего хранилища."""

import threading
from types import SimpleNamespace

import keyring
import keyring.backend
import keyring.errors
import pytest
from yandex_music.exceptions import DeviceAuthError, NetworkError, TimedOutError

from yandex_music_downloader_ui.services import auth
from yandex_music_downloader_ui.services.auth import (
    DEVICE_NAME,
    KEYRING_SERVICE,
    AccountInfo,
    KeyringTokenStore,
    LoginCancelledError,
    LoginCode,
    LoginExpiredError,
    LoginFailedError,
    MemoryTokenStore,
    TokenStorageError,
    account_info,
    device_login,
)
from yandex_music_downloader_ui.services.client import ConnectionFailedError

# --- хранилище ------------------------------------------------------------------------


class FakeKeyring(keyring.backend.KeyringBackend):
    priority = 1

    def __init__(self, broken: bool = False) -> None:
        super().__init__()
        self.data: dict[tuple[str, str], str] = {}
        self.broken = broken

    def _check(self) -> None:
        if self.broken:
            raise keyring.errors.KeyringError("хранилище заблокировано")

    def get_password(self, service, username):
        self._check()
        return self.data.get((service, username))

    def set_password(self, service, username, password):
        self._check()
        self.data[(service, username)] = password

    def delete_password(self, service, username):
        self._check()
        if (service, username) not in self.data:
            raise keyring.errors.PasswordDeleteError("нет записи")
        del self.data[(service, username)]


@pytest.fixture
def fake_keyring():
    previous = keyring.get_keyring()
    backend = FakeKeyring()
    keyring.set_keyring(backend)
    yield backend
    keyring.set_keyring(previous)


def test_keyring_roundtrip(fake_keyring: FakeKeyring) -> None:
    store = KeyringTokenStore()
    assert store.load() is None
    store.save("secret-token")
    assert fake_keyring.data == {(KEYRING_SERVICE, "token"): "secret-token"}
    assert store.load() == "secret-token"
    store.clear()
    assert store.load() is None
    store.clear()  # повторный выход не падает


def test_keyring_errors_become_storage_error(fake_keyring: FakeKeyring) -> None:
    fake_keyring.broken = True
    store = KeyringTokenStore()
    for call in (store.load, lambda: store.save("t"), store.clear):
        with pytest.raises(TokenStorageError):
            call()


def test_memory_store() -> None:
    store = MemoryTokenStore("a")
    assert store.load() == "a"
    store.save("b")
    assert store.load() == "b"
    store.clear()
    assert store.load() is None


# --- аккаунт ------------------------------------------------------------------------


def _me(plus: bool | None, **account):
    acc = SimpleNamespace(uid=7, login="dima", display_name=None, full_name=None, **account)
    return SimpleNamespace(
        me=SimpleNamespace(
            account=acc, plus=None if plus is None else SimpleNamespace(has_plus=plus)
        )
    )


def test_account_info_names_and_plus() -> None:
    assert account_info(
        _me(
            True,
        )
    ) == AccountInfo(7, "dima", "dima", True)
    client = _me(False)
    client.me.account.display_name = "Дмитрий К."
    assert account_info(client) == AccountInfo(7, "Дмитрий К.", "dima", False)
    assert account_info(_me(None)).has_plus is False
    assert account_info(SimpleNamespace(me=None)).name == "Аккаунт"


def test_connect_hides_token_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth, "create_client", lambda token: _me(True))
    session = auth.connect("  secret-token  ")
    assert session.token == "secret-token"
    assert "secret" not in repr(session)


# --- вход по коду --------------------------------------------------------------------


class FakeDeviceClient:
    def __init__(self, answers: list, code_error: Exception | None = None) -> None:
        self.answers = list(answers)
        self.code_error = code_error
        self.polls = 0
        self.device_name = None

    def request_device_code(self, device_name=None):
        self.device_name = device_name
        if self.code_error:
            raise self.code_error
        return SimpleNamespace(
            device_code="dev", user_code="ABCD-1234",
            verification_url="https://ya.ru/device", expires_in=300, interval=5,
        )  # fmt: skip

    def poll_device_token(self, device_code):
        assert device_code == "dev"
        self.polls += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def _login(client, cancel=None):
    codes: list[LoginCode] = []
    token = device_login(codes.append, cancel or threading.Event(), client, poll_interval=0)
    return token, codes


def test_device_login_waits_then_returns_token() -> None:
    client = FakeDeviceClient([None, None, SimpleNamespace(access_token="tok")])
    token, codes = _login(client)
    assert token == "tok" and client.polls == 3
    assert codes == [LoginCode("ABCD-1234", "https://ya.ru/device", 300)]
    assert client.device_name == DEVICE_NAME


def test_network_blip_does_not_stop_login() -> None:
    client = FakeDeviceClient(
        [TimedOutError(), NetworkError("сеть"), SimpleNamespace(access_token="t")]
    )
    assert _login(client)[0] == "t"


@pytest.mark.parametrize(
    ("message", "error"),
    [("expired_token", LoginExpiredError), ("access_denied", LoginFailedError),
     ("invalid_client", LoginFailedError)],
)  # fmt: skip
def test_oauth_errors(message: str, error: type[Exception]) -> None:
    with pytest.raises(error):
        _login(FakeDeviceClient([DeviceAuthError(message)]))


def test_cancel_stops_immediately() -> None:
    cancel = threading.Event()
    cancel.set()
    client = FakeDeviceClient([])
    with pytest.raises(LoginCancelledError):
        _login(client, cancel)
    assert client.polls == 0


def test_cancel_interrupts_long_wait() -> None:
    cancel = threading.Event()
    client = FakeDeviceClient([])
    threading.Timer(0.05, cancel.set).start()
    with pytest.raises(LoginCancelledError):
        device_login(lambda code: None, cancel, client)  # интервал 5 с, но выход сразу


def test_no_code_without_network() -> None:
    with pytest.raises(ConnectionFailedError):
        _login(FakeDeviceClient([], code_error=NetworkError("нет сети")))


def test_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    times = iter([0.0, 100.0, 301.0])
    monkeypatch.setattr(auth.time, "monotonic", lambda: next(times))
    with pytest.raises(LoginExpiredError):
        _login(FakeDeviceClient([None, None]))
