"""Target → источник для скачивания: заголовок для предпросмотра и полный список треков.

* :func:`preview` — быстро: название, подпись, обложка, число треков.
* :func:`resolve` — то же плюс **весь** список треков сразу. Полный список нужен,
  чтобы сохранить задание до начала загрузки и уметь продолжить её после обрыва.

Решения:
* артист — только его альбомы, включая синглы и EP (``artists_direct_albums``);
* чужое «Мне нравится» — папка ``Мне нравится (Имя владельца)``, своё — ``Мне нравится``;
* порядок треков плейлиста — как отдаёт сервер (как на сайте).
"""

from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime

from yandex_music import Album, Client, Playlist, Track
from yandex_music.exceptions import NetworkError, NotFoundError, UnauthorizedError

from ..core.links import Target, TargetKind
from ..core.paths import DEFAULT_ALBUM_TEMPLATE, DEFAULT_PLAYLIST_TEMPLATE, TrackMeta
from ..core.tagging import TrackTags
from .client import AuthError, current_user_id

COVER_SIZE = "1000x1000"
# Годы раньше этого считаем заглушкой (у Яндекса встречается 1899 / 1899-12-31).
MIN_YEAR = 1901
TRACKS_PAGE_SIZE = 50
ALBUMS_PAGE_SIZE = 50
TRACK_URL = "https://music.yandex.ru/album/{album_id}/track/{track_id}"
TRACK_URL_NO_ALBUM = "https://music.yandex.ru/track/{track_id}"

# Колбэк прогресса получения списка: (сколько уже готово, сколько всего или None).
ProgressCallback = Callable[[int, int | None], None]


class ResolveError(Exception):
    """Не удалось получить то, на что указывает ссылка."""


class ResolveNetworkError(ResolveError):
    """Яндекс.Музыка не ответила: нет сети или сервер недоступен."""


@dataclass(frozen=True)
class ResolvedTrack:
    track_id: str
    album_id: str | None
    available: bool
    unavailable_reason: str | None
    meta: TrackMeta
    tags: TrackTags  # без обложки: её скачивает загрузчик, один раз на альбом
    cover_url: str | None

    @property
    def display_title(self) -> str:
        return self.meta.title or self.track_id

    @property
    def display_artists(self) -> str:
        return ", ".join(self.meta.artists)


@dataclass(frozen=True)
class SourceInfo:
    target: Target
    title: str
    subtitle: str | None
    cover_url: str | None
    track_count: int | None
    template: str
    # Только для артиста: число его альбомов (включая синглы и EP). Число треков
    # в предпросмотре артиста не показываем: сервер считает и чужие релизы с его участием.
    album_count: int | None = None
    # Для альбома и трека: год выпуска (без дат-заглушек). Для трека — ещё и альбом.
    year: int | None = None
    album_title: str | None = None


@dataclass(frozen=True)
class Source:
    info: SourceInfo
    tracks: tuple[ResolvedTrack, ...]


# --- публичные функции ------------------------------------------------------------


def preview(client: Client, target: Target) -> SourceInfo:
    """Заголовок для предпросмотра. Одна-две быстрых операции, без списка треков."""
    with _api_errors(target):
        match target.kind:
            case TargetKind.TRACK:
                return _track_info(target, _fetch_track(client, target.id))
            case TargetKind.ALBUM:
                return _album_info(target, _fetch_album(client, target.id))
            case TargetKind.ARTIST:
                return _artist_info(client, target)
            case TargetKind.PLAYLIST:
                return _playlist_info(client, target, _fetch_playlist(client, target))
    raise ResolveError(f"Неизвестный тип ссылки: {target.kind}")


def resolve(client: Client, target: Target, on_progress: ProgressCallback | None = None) -> Source:
    """Заголовок и полный список треков."""
    progress = on_progress or (lambda _done, _total: None)
    with _api_errors(target):
        match target.kind:
            case TargetKind.TRACK:
                track = _fetch_track(client, target.id)
                tracks = (convert_track(track),)
                info = _track_info(target, track)
            case TargetKind.ALBUM:
                album = _fetch_album(client, target.id)
                info = _album_info(target, album)
                tracks = tuple(_album_tracks(album))
            case TargetKind.ARTIST:
                info = _artist_info(client, target)
                tracks = tuple(_artist_tracks(client, target.id, progress))
            case TargetKind.PLAYLIST:
                playlist = _fetch_playlist(client, target)
                info = _playlist_info(client, target, playlist)
                tracks = tuple(_playlist_tracks(client, playlist, info.title, progress))
            case _:
                raise ResolveError(f"Неизвестный тип ссылки: {target.kind}")
    progress(len(tracks), len(tracks))
    return Source(info=replace(info, track_count=len(tracks)), tracks=tracks)


# --- перевод трека в наши структуры -------------------------------------------------


def convert_track(
    track: Track,
    album: Album | None = None,
    volumes: Sequence[Sequence[Track]] | None = None,
    playlist: str | None = None,
) -> ResolvedTrack:
    """Трек библиотеки → :class:`ResolvedTrack`.

    ``album`` — альбом, в контексте которого трек скачивается (по умолчанию первый
    из ``track.albums``). ``volumes`` — все диски альбома, если известны: из них берутся
    число дисков и ширина номера.
    """
    track_album = track.albums[0] if track.albums else None
    album = album or track_album
    # Позиция трека хранится в «кратком» альбоме внутри трека.
    position = (track_album.track_position if track_album else None) or (
        album.track_position if album else None
    )
    number = position.index if position else None
    disc = position.volume if position else None

    disc_count = len(volumes) if volumes else 1
    max_number = max((len(v) for v in volumes), default=0) if volumes else None
    if volumes and disc and 0 < disc <= len(volumes):
        track_total: int | None = len(volumes[disc - 1])
    else:
        track_total = album.track_count if album else None

    artists = tuple(a.name for a in track.artists if a.name)
    album_artists = tuple(a.name for a in (album.artists if album else []) if a.name)
    album_title = full_title(album.title, album.version) if album else None
    title = full_title(track.title, track.version)
    year, release_date = album_dates(album)
    genre = album.genre if album else None
    album_id = str(album.id) if album and album.id is not None else None
    track_id = str(track.id)
    url = (
        TRACK_URL.format(album_id=album_id, track_id=track_id)
        if album_id
        else TRACK_URL_NO_ALBUM.format(track_id=track_id)
    )

    meta = TrackMeta(
        title=title,
        artists=artists,
        album=album_title,
        album_artists=album_artists,
        year=year,
        number=number,
        disc=disc,
        disc_count=disc_count,
        max_number=max_number or None,
        playlist=playlist,
        track_id=track_id,
        album_id=album_id,
        artist_id=str(track.artists[0].id) if track.artists and track.artists[0].id else None,
    )
    tags = TrackTags(
        title=title,
        artists=artists,
        album=album_title,
        album_artists=album_artists,
        year=year,
        release_date=release_date,
        number=number,
        track_total=track_total,
        disc=disc,
        disc_total=disc_count if volumes else None,
        genre=genre,
        url=url,
    )
    available = bool(track.available)
    reason = None if available else (track.error or "Трек недоступен для скачивания")
    cover_uri = (album.cover_uri if album else None) or track.cover_uri
    return ResolvedTrack(
        track_id=track_id,
        album_id=album_id,
        available=available,
        unavailable_reason=reason,
        meta=meta,
        tags=tags,
        cover_url=cover_url(cover_uri),
    )


def album_dates(album: Album | None) -> tuple[int | None, str | None]:
    """Год и дата выпуска альбома без дат-заглушек.

    Яндекс у части альбомов отдаёт «нулевую» дату: ``year=1899``,
    ``release_date=1899-12-31``. Такие значения считаем неизвестными.
    Год берётся из первого правдоподобного поля: ``year`` → ``original_release_year``
    → год из ``start_date``. Полная дата записывается, только если она правдоподобна
    и совпадает с выбранным годом. ``pub_date`` трека не используем: это дата
    появления на сервисе, а не выпуска.
    """
    if album is None:
        return None, None
    year = next(
        (
            y
            for y in (album.year, album.original_release_year, _date_year(album.start_date))
            if _plausible_year(y)
        ),
        None,
    )
    release_date = _date_part(album.release_date)
    if release_date is not None and (year is None or _date_year(release_date) != year):
        release_date = None
    return year, release_date


def _plausible_year(year: int | None) -> bool:
    return year is not None and MIN_YEAR <= year <= datetime.now().year + 1


def _date_part(value: str | None) -> str | None:
    """``YYYY-MM-DD`` из даты сервера (``2007-09-25T00:00:00+04:00``) или ``None``."""
    if not value or len(value) < 10:
        return None
    try:
        parsed = date.fromisoformat(value[:10])
    except ValueError:
        return None
    return value[:10] if _plausible_year(parsed.year) else None


def _date_year(value: str | None) -> int | None:
    if not value or len(value) < 4 or not value[:4].isdigit():
        return None
    return int(value[:4])


def full_title(title: str | None, version: str | None) -> str | None:
    """«Название (Версия)», как показывает сайт."""
    if not title:
        return None
    return f"{title} ({version})" if version else title


def cover_url(uri: str | None, size: str = COVER_SIZE) -> str | None:
    if not uri:
        return None
    url = uri.replace("%%", size)
    return url if url.startswith("http") else f"https://{url}"


def resized_cover_url(url: str, size: str) -> str:
    """Та же обложка другого размера: для предпросмотра хватает маленькой."""
    suffix = f"/{COVER_SIZE}"
    return url[: -len(suffix)] + f"/{size}" if url.endswith(suffix) else url


# --- трек и альбом ------------------------------------------------------------------


def _fetch_track(client: Client, track_id: str) -> Track:
    tracks = client.tracks([track_id])
    if not tracks:
        raise ResolveError("Трек не найден")
    return tracks[0]


def _track_info(target: Target, track: Track) -> SourceInfo:
    album = track.albums[0] if track.albums else None
    return SourceInfo(
        target=target,
        title=full_title(track.title, track.version) or target.id,
        subtitle=", ".join(a.name for a in track.artists if a.name) or None,
        cover_url=cover_url((album.cover_uri if album else None) or track.cover_uri),
        track_count=1,
        template=DEFAULT_ALBUM_TEMPLATE,
        year=album_dates(album)[0],
        album_title=full_title(album.title, album.version) if album else None,
    )


def _fetch_album(client: Client, album_id: str | int) -> Album:
    album = client.albums_with_tracks(album_id)
    if album is None or album.id is None:
        raise ResolveError("Альбом не найден")
    return album


def _album_info(target: Target, album: Album) -> SourceInfo:
    return SourceInfo(
        target=target,
        title=full_title(album.title, album.version) or target.id,
        subtitle=", ".join(a.name for a in album.artists if a.name) or None,
        cover_url=cover_url(album.cover_uri),
        track_count=album.track_count,
        template=DEFAULT_ALBUM_TEMPLATE,
        year=album_dates(album)[0],
    )


def _album_tracks(album: Album) -> Iterable[ResolvedTrack]:
    volumes = album.volumes or []
    for volume in volumes:
        for track in volume:
            yield convert_track(track, album=album, volumes=volumes)


# --- артист -------------------------------------------------------------------------


def _artist_info(client: Client, target: Target) -> SourceInfo:
    artists = client.artists([target.id])
    if not artists or artists[0].id is None:
        raise ResolveError("Исполнитель не найден")
    artist = artists[0]
    cover = artist.cover.uri if artist.cover else None
    # Одна маленькая страница: из неё нужен только pager.total — число альбомов.
    first_page = client.artists_direct_albums(target.id, page=0, page_size=1, sort_by="year")
    album_count = None
    if first_page is not None:
        album_count = first_page.pager.total if first_page.pager else len(first_page.albums)
    return SourceInfo(
        target=target,
        title=artist.name or target.id,
        subtitle="Исполнитель",
        cover_url=cover_url(cover or artist.og_image),
        track_count=None,
        template=DEFAULT_ALBUM_TEMPLATE,
        album_count=album_count,
    )


def _artist_album_list(client: Client, artist_id: str) -> list[Album]:
    albums: list[Album] = []
    page = 0
    while True:
        result = client.artists_direct_albums(
            artist_id, page=page, page_size=ALBUMS_PAGE_SIZE, sort_by="year"
        )
        if result is None or not result.albums:
            break
        albums.extend(a for a in result.albums if a.id is not None)
        pager = result.pager
        if pager is None or (pager.page + 1) * pager.per_page >= pager.total:
            break
        page = pager.page + 1
    return albums


def _artist_tracks(
    client: Client, artist_id: str, progress: ProgressCallback
) -> Iterable[ResolvedTrack]:
    albums = _artist_album_list(client, artist_id)
    total = sum(a.track_count or 0 for a in albums) or None
    done = 0
    progress(done, total)
    for brief in albums:
        album = client.albums_with_tracks(brief.id) if brief.id is not None else None
        if album is None:
            continue
        for resolved in _album_tracks(album):
            done += 1
            yield resolved
        progress(done, total)


# --- плейлист -----------------------------------------------------------------------


def _fetch_playlist(client: Client, target: Target) -> Playlist:
    if target.owner:
        playlist = client.users_playlists(target.id, target.owner)
    else:
        playlist = client.playlist(target.id)
    if playlist is None or isinstance(playlist, list):
        raise ResolveError("Плейлист не найден или скрыт владельцем")
    return playlist


def _playlist_title(client: Client, target: Target, playlist: Playlist) -> str:
    title = playlist.title or "Плейлист"
    owner = playlist.owner
    if target.is_liked_playlist and owner is not None:
        if owner.uid != current_user_id(client):
            name = owner.name or owner.display_name or owner.login
            if name:
                title = f"{title} ({name})"
    return title


def _playlist_info(client: Client, target: Target, playlist: Playlist) -> SourceInfo:
    owner = playlist.owner
    owner_name = (owner.name or owner.display_name or owner.login) if owner else None
    cover = playlist.cover
    uri = (cover.uri or (cover.items_uri[0] if cover.items_uri else None)) if cover else None
    return SourceInfo(
        target=target,
        title=_playlist_title(client, target, playlist),
        subtitle=owner_name,
        cover_url=cover_url(uri or playlist.og_image),
        track_count=playlist.track_count,
        template=DEFAULT_PLAYLIST_TEMPLATE,
    )


def _playlist_tracks(
    client: Client, playlist: Playlist, folder_title: str, progress: ProgressCallback
) -> Iterable[ResolvedTrack]:
    shorts = list(playlist.tracks or [])
    if not shorts and playlist.track_count and playlist.kind is not None and playlist.owner:
        # Плейлист пришёл без списка треков: запрашиваем его по владельцу и номеру.
        full = client.users_playlists(playlist.kind, playlist.owner.uid)
        if isinstance(full, Playlist):
            shorts = list(full.tracks or [])

    total = len(shorts)
    progress(0, total)
    known = {str(s.id): s.track for s in shorts if s.track is not None}
    missing = [str(s.id) for s in shorts if s.track is None]
    for start in range(0, len(missing), TRACKS_PAGE_SIZE):
        for track in client.tracks(missing[start : start + TRACKS_PAGE_SIZE]):
            known[str(track.id)] = track
        progress(len(known), total)

    for short in shorts:
        track = known.get(str(short.id))
        if track is not None:
            yield convert_track(track, playlist=folder_title)


# --- ошибки -------------------------------------------------------------------------


_KIND_NAMES = {
    TargetKind.TRACK: "Трек",
    TargetKind.ALBUM: "Альбом",
    TargetKind.ARTIST: "Исполнитель",
    TargetKind.PLAYLIST: "Плейлист",
}


@contextmanager
def _api_errors(target: Target) -> Iterator[None]:
    """Переводит исключения библиотеки в понятные ошибки."""
    name = _KIND_NAMES.get(target.kind, "Объект")
    try:
        yield
    except NotFoundError as exc:
        raise ResolveError(f"{name} не найден") from exc
    except UnauthorizedError as exc:
        raise AuthError("Токен недействителен: войдите заново") from exc
    except NetworkError as exc:
        raise ResolveNetworkError(f"Ошибка сети: {exc}") from exc
