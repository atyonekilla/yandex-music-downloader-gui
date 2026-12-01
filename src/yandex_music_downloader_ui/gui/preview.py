"""Предпросмотр ссылки: что скачается, ещё до нажатия «Скачать».

Через полсекунды после последнего изменения поля (или сразу по Enter) ссылка
разбирается без сети. Если она подходит и вход выполнен, в фоне запрашивается
заголовок (``resolver.preview``), затем отдельно — маленькая обложка.

Каждая проверка получает номер; ответы от прежних проверок выбрасываются, чтобы
медленный ответ по старой ссылке не перезаписал новую.
"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal

from ..core.links import LinkError, Target, TargetKind, parse_link
from ..services.client import AuthError
from ..services.resolver import (
    ResolveError,
    ResolveNetworkError,
    SourceInfo,
    preview,
    resized_cover_url,
)
from .workers import TaskRunner

DELAY_MS = 500
PREVIEW_COVER_SIZE = "200x200"
INVALID_LINK = (
    "Это не ссылка на Яндекс.Музыку. Подходят: альбом, трек, плейлист, «Мне нравится», артист"
)
NEED_LOGIN = "Чтобы посмотреть, что по ссылке, войдите"
AUTH_EXPIRED = "Вход устарел — войдите снова"
NO_NETWORK = "Нет связи с Яндексом. Проверьте интернет"


class PreviewStatus(StrEnum):
    EMPTY = "empty"  # поле пустое
    INVALID = "invalid"  # не ссылка на Яндекс.Музыку
    NEED_LOGIN = "need_login"  # ссылка верная, но без входа не посмотреть
    LOADING = "loading"
    READY = "ready"
    ERROR = "error"  # не найдено, нет сети, вход устарел


@dataclass(frozen=True)
class PreviewState:
    status: PreviewStatus
    target: Target | None = None
    info: SourceInfo | None = None
    message: str = ""


def _retrieve(client: Any, url: str) -> bytes:
    return client.request.retrieve(url)


class LinkPreview(QObject):
    state_changed = Signal(object)  # PreviewState
    cover_loaded = Signal(str, object)  # (cover_url из SourceInfo, байты картинки)
    auth_expired = Signal()

    def __init__(
        self,
        runner: TaskRunner,
        preview_fn: Callable[[Any, Target], SourceInfo] = preview,
        fetch_cover: Callable[[Any, str], bytes] = _retrieve,
        delay_ms: int = DELAY_MS,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.runner = runner
        self.preview_fn = preview_fn
        self.fetch_cover = fetch_cover
        self.client: Any = None
        self.state = PreviewState(PreviewStatus.EMPTY)
        self._text = ""
        self._generation = 0
        self._covers: dict[str, bytes] = {}
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(delay_ms)
        self._timer.timeout.connect(self._evaluate)

    # --- входы ------------------------------------------------------------------------

    def set_text(self, text: str) -> None:
        self._text = text
        if not text.strip():
            self._timer.stop()
            self._evaluate()  # пустое поле — заглушка сразу, без задержки
        else:
            self._timer.start()

    def check_now(self) -> None:
        self._timer.stop()
        self._evaluate(force=True)

    def set_client(self, client: Any) -> None:
        """Вход или выход: ссылку в поле проверяем заново."""
        self.client = client
        if self.state.status is not PreviewStatus.EMPTY:
            self._timer.stop()
            self._evaluate(force=True)

    # --- проверка ---------------------------------------------------------------------

    def _evaluate(self, force: bool = False) -> None:
        text = self._text.strip()
        if not text:
            self._set(PreviewState(PreviewStatus.EMPTY))
            return
        try:
            target = parse_link(text)
        except LinkError:
            self._set(PreviewState(PreviewStatus.INVALID, message=INVALID_LINK))
            return
        if self.client is None:
            self._set(PreviewState(PreviewStatus.NEED_LOGIN, target, message=NEED_LOGIN))
            return
        busy_or_done = (PreviewStatus.LOADING, PreviewStatus.READY)
        if not force and self.state.target == target and self.state.status in busy_or_done:
            return  # та же ссылка (например, дописали ?utm=…) — не запрашиваем снова

        self._set(PreviewState(PreviewStatus.LOADING, target))
        generation = self._generation
        client = self.client
        self.runner.start(
            lambda _task: self.preview_fn(client, target),
            on_done=lambda info: self._loaded(generation, target, info),
            on_failed=lambda exc: self._failed(generation, target, exc),
        )

    def _loaded(self, generation: int, target: Target, info: SourceInfo) -> None:
        if generation != self._generation:
            return
        self._set(PreviewState(PreviewStatus.READY, target, info))
        if info.cover_url:
            self._load_cover(self._generation, info.cover_url)

    def _failed(self, generation: int, target: Target, exc: Exception) -> None:
        if generation != self._generation:
            return
        if isinstance(exc, AuthError):
            message = AUTH_EXPIRED
        elif isinstance(exc, ResolveNetworkError):
            message = NO_NETWORK
        elif isinstance(exc, ResolveError):
            message = str(exc)
        else:
            message = f"Не получилось открыть ссылку: {exc}"
        self._set(PreviewState(PreviewStatus.ERROR, target, message=message))
        if isinstance(exc, AuthError):
            self.auth_expired.emit()

    def _load_cover(self, generation: int, url: str) -> None:
        if url in self._covers:
            self.cover_loaded.emit(url, self._covers[url])
            return
        client = self.client
        small = resized_cover_url(url, PREVIEW_COVER_SIZE)

        def done(data: bytes) -> None:
            self._covers[url] = data
            if generation == self._generation:
                self.cover_loaded.emit(url, data)

        # Без обложки предпросмотр всё равно полезен: ошибку молча пропускаем.
        self.runner.start(
            lambda _task: self.fetch_cover(client, small), on_done=done, on_failed=lambda e: None
        )

    def _set(self, state: PreviewState) -> None:
        self._generation += 1
        self.state = state
        self.state_changed.emit(state)


# --- подписи ------------------------------------------------------------------------------


def plural(n: int, forms: tuple[str, str, str]) -> str:
    """1 трек, 2 трека, 5 треков."""
    if n % 10 == 1 and n % 100 != 11:
        form = forms[0]
    elif 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        form = forms[1]
    else:
        form = forms[2]
    return f"{n} {form}"


TRACKS = ("трек", "трека", "треков")
ALBUMS = ("альбом", "альбома", "альбомов")


def describe(info: SourceInfo) -> str:
    """Строка под названием: кто, когда, сколько."""
    parts: list[str | None]
    match info.target.kind:
        case TargetKind.ALBUM:
            parts = [info.subtitle, _year(info.year), _count(info.track_count, TRACKS)]
        case TargetKind.TRACK:
            parts = [info.subtitle, info.album_title, _year(info.year)]
        case TargetKind.ARTIST:
            parts = ["Исполнитель", _count(info.album_count, ALBUMS)]
        case _:
            parts = [info.subtitle, _count(info.track_count, TRACKS)]
    return " · ".join(p for p in parts if p)


def _year(year: int | None) -> str | None:
    return str(year) if year else None


def _count(n: int | None, forms: tuple[str, str, str]) -> str | None:
    return plural(n, forms) if n is not None else None
