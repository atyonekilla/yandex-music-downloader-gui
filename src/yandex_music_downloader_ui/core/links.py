"""Разбор ссылок на Яндекс.Музыку.

Поддерживаемые виды ссылок::

    https://music.yandex.ru/album/<album>/track/<track>   трек
    https://music.yandex.ru/track/<track>                 трек
    https://music.yandex.ru/album/<album>                 альбом
    https://music.yandex.ru/artist/<artist>[/...]         артист (любая вкладка)
    https://music.yandex.ru/playlists/<uuid>              плейлист по UUID
    https://music.yandex.ru/playlists/lk.<uuid>           «Мне нравится» (любого пользователя)
    https://music.yandex.ru/users/<login>/playlists/<n>   плейлист пользователя (старый вид)

Схема (http/https) и `www.` необязательны, параметры (`?utm_...`) и якорь
отбрасываются. Домены: music.yandex.ru/.com/.by/.kz/.uz.
"""

import re
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import quote, urlsplit


class LinkError(ValueError):
    """Ссылка не распознана."""


class TargetKind(StrEnum):
    TRACK = "track"
    ALBUM = "album"
    ARTIST = "artist"
    PLAYLIST = "playlist"


@dataclass(frozen=True)
class Target:
    """Что именно нужно скачать.

    Для плейлиста возможны два варианта:
    * по UUID: ``id`` — UUID вместе с префиксом (``lk.…``), ``owner`` — ``None``;
    * по пользователю: ``id`` — номер плейлиста (kind), ``owner`` — логин.
    """

    kind: TargetKind
    id: str
    owner: str | None = None

    @property
    def is_liked_playlist(self) -> bool:
        """Плейлист «Мне нравится». Префикс ``lk.`` замечен на таких ссылках."""
        return self.kind is TargetKind.PLAYLIST and self.id.startswith("lk.")

    @property
    def web_url(self) -> str:
        """Страница на music.yandex.ru — открыть в браузере и проверить, то ли это."""
        base = "https://music.yandex.ru"
        match self.kind:
            case TargetKind.PLAYLIST if self.owner:
                return f"{base}/users/{quote(self.owner)}/playlists/{self.id}"
            case TargetKind.PLAYLIST:
                return f"{base}/playlists/{self.id}"
            case _:
                return f"{base}/{self.kind.value}/{self.id}"


_HOST_RE = re.compile(r"^(?:www\.)?music\.yandex\.(?:ru|com|by|kz|uz)$")
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"

# Порядок важен: трек внутри альбома проверяется раньше альбома.
_PATTERNS: list[tuple[re.Pattern[str], TargetKind]] = [
    (re.compile(p, re.IGNORECASE), kind)
    for p, kind in [
        (r"^/album/\d+/track/(?P<id>\d+)$", TargetKind.TRACK),
        (r"^/track/(?P<id>\d+)$", TargetKind.TRACK),
        (r"^/album/(?P<id>\d+)$", TargetKind.ALBUM),
        (r"^/artist/(?P<id>\d+)(?:/[\w-]+)?$", TargetKind.ARTIST),
        (rf"^/playlists/(?P<id>(?:[a-z]{{2}}\.)?{_UUID})$", TargetKind.PLAYLIST),
        (r"^/users/(?P<owner>[^/]+)/playlists/(?P<id>\d+)$", TargetKind.PLAYLIST),
    ]
]


def parse_link(text: str) -> Target:
    """Разбирает ссылку на Яндекс.Музыку. Бросает :class:`LinkError`, если не получилось."""
    raw = text.strip()
    if not raw:
        raise LinkError("Ссылка пустая")
    if "://" not in raw:
        raw = "https://" + raw

    parts = urlsplit(raw)
    host = (parts.hostname or "").lower()
    if not _HOST_RE.match(host):
        raise LinkError(f"Это не ссылка на Яндекс.Музыку: {text.strip()}")

    path = parts.path.rstrip("/")
    for pattern, kind in _PATTERNS:
        if match := pattern.match(path):
            groups = match.groupdict()
            # UUID приводим к нижнему регистру, логин владельца оставляем как есть.
            return Target(kind=kind, id=groups["id"].lower(), owner=groups.get("owner"))

    raise LinkError(
        "Ссылка не распознана. Поддерживаются ссылки на трек, альбом, артиста и плейлист."
    )
