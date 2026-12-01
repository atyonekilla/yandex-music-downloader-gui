"""Тесты resolver на поддельном клиенте, который отдаёт настоящие модели yandex-music."""

from types import SimpleNamespace

import pytest
from yandex_music import (
    Album,
    Artist,
    Client,
    Counts,
    Cover,
    Pager,
    Playlist,
    Track,
    TrackPosition,
    TrackShort,
    User,
)
from yandex_music.artist.artist_albums import ArtistAlbums
from yandex_music.exceptions import NotFoundError, TimedOutError, UnauthorizedError

from yandex_music_downloader_ui.core.links import parse_link
from yandex_music_downloader_ui.core.paths import (
    DEFAULT_ALBUM_TEMPLATE,
    DEFAULT_PLAYLIST_TEMPLATE,
    build_path,
)
from yandex_music_downloader_ui.services import client as client_module
from yandex_music_downloader_ui.services.client import AuthError, create_client
from yandex_music_downloader_ui.services.resolver import (
    ResolveError,
    ResolveNetworkError,
    album_dates,
    convert_track,
    cover_url,
    full_title,
    preview,
    resized_cover_url,
    resolve,
)

ME = 1
OTHER = 2

ARTIST = Artist(id=100, name="The White Stripes")


def make_track(
    track_id: int,
    title: str = "Song",
    album_id: int = 500,
    index: int = 1,
    volume: int = 1,
    available: bool = True,
    artists: list[Artist] | None = None,
    version: str | None = None,
) -> Track:
    brief = Album(
        id=album_id,
        title="Elephant",
        artists=[ARTIST],
        track_position=TrackPosition(volume=volume, index=index),
        year=2003,
        cover_uri="avatars.yandex.net/get-music-content/x/%%",
    )
    return Track(
        id=track_id,
        title=title,
        version=version,
        artists=artists if artists is not None else [ARTIST],
        albums=[brief],
        available=available,
    )


def make_album(album_id: int, volumes: list[list[Track]], **kwargs) -> Album:
    return Album(
        id=album_id,
        title=kwargs.pop("title", "Elephant"),
        artists=[ARTIST],
        year=2003,
        release_date="2003-03-01T00:00:00+03:00",
        genre="rock",
        track_count=sum(len(v) for v in volumes),
        cover_uri="avatars.yandex.net/get-music-content/a/%%",
        volumes=volumes,
        **kwargs,
    )


class FakeClient:
    def __init__(self, me_uid: int | None = ME) -> None:
        self.me = SimpleNamespace(account=SimpleNamespace(uid=me_uid))
        self.track_map: dict[str, Track] = {}
        self.album_map: dict[str, Album] = {}
        self.artist_map: dict[str, Artist] = {}
        self.artist_album_pages: dict[str, list[ArtistAlbums]] = {}
        self.uuid_playlists: dict[str, Playlist] = {}
        self.user_playlists: dict[tuple[str, str], Playlist] = {}
        self.calls: list[tuple] = []
        self.raise_on: dict[str, Exception] = {}

    def _call(self, name: str, *args) -> None:
        self.calls.append((name, *args))
        if name in self.raise_on:
            raise self.raise_on[name]

    def tracks(self, ids):
        self._call("tracks", tuple(ids))
        return [self.track_map[str(i)] for i in ids if str(i) in self.track_map]

    def albums_with_tracks(self, album_id):
        self._call("albums_with_tracks", str(album_id))
        return self.album_map.get(str(album_id))

    def artists(self, ids):
        self._call("artists", tuple(ids))
        return [self.artist_map[str(i)] for i in ids if str(i) in self.artist_map]

    def artists_direct_albums(self, artist_id, page=0, page_size=20, sort_by="year"):
        self._call("artists_direct_albums", str(artist_id), page)
        pages = self.artist_album_pages.get(str(artist_id), [])
        return pages[page] if page < len(pages) else None

    def playlist(self, uuid):
        self._call("playlist", uuid)
        if uuid not in self.uuid_playlists:
            raise NotFoundError("not found")
        return self.uuid_playlists[uuid]

    def users_playlists(self, kind, user_id):
        self._call("users_playlists", str(kind), str(user_id))
        return self.user_playlists.get((str(kind), str(user_id)))


def counts(tracks: int) -> Counts:
    return Counts(tracks=tracks, direct_albums=0, also_albums=0, also_tracks=0)


def target(url: str):
    return parse_link(url)


# --- мелкие функции ---------------------------------------------------------------


def test_full_title_and_cover_url() -> None:
    assert full_title("Song", "Remastered") == "Song (Remastered)"
    assert full_title("Song", None) == "Song"
    assert full_title(None, "x") is None
    assert cover_url("avatars.yandex.net/x/%%") == "https://avatars.yandex.net/x/1000x1000"
    assert cover_url(None) is None


# --- перевод трека ------------------------------------------------------------------


def test_convert_track_fields() -> None:
    album = make_album(500, [[make_track(1, index=1), make_track(2, index=2)]])
    track = make_track(
        2,
        title="Seven Nation Army",
        index=2,
        version="Live",
        artists=[ARTIST, Artist(id=101, name="Guest")],
    )
    resolved = convert_track(track, album=album, volumes=album.volumes)

    assert resolved.track_id == "2" and resolved.album_id == "500"
    assert resolved.available and resolved.unavailable_reason is None
    assert resolved.meta.title == "Seven Nation Army (Live)"
    assert resolved.meta.artists == ("The White Stripes", "Guest")
    assert resolved.meta.album_artists == ("The White Stripes",)
    assert (resolved.meta.number, resolved.meta.disc, resolved.meta.disc_count) == (2, 1, 1)
    assert resolved.tags.release_date == "2003-03-01"
    assert resolved.tags.genre == "rock"
    assert (resolved.tags.number, resolved.tags.track_total) == (2, 2)
    assert resolved.tags.url == "https://music.yandex.ru/album/500/track/2"
    assert resolved.tags.cover is None  # обложку качает загрузчик
    assert resolved.cover_url == "https://avatars.yandex.net/get-music-content/a/1000x1000"
    assert resolved.display_artists == "The White Stripes, Guest"


def test_convert_unavailable_track() -> None:
    resolved = convert_track(make_track(1, available=False))
    assert not resolved.available
    assert resolved.unavailable_reason


def test_convert_track_without_album() -> None:
    track = Track(id=7, title="Lonely", artists=[], albums=[], available=True)
    resolved = convert_track(track)
    assert resolved.album_id is None and resolved.meta.album is None
    assert resolved.tags.url == "https://music.yandex.ru/track/7"
    assert build_path(DEFAULT_ALBUM_TEMPLATE, resolved.meta).parts == (
        "Unknown Artist",
        "Unknown Album",
        "00 - Lonely",
    )


# --- трек и альбом ----------------------------------------------------------------


def test_resolve_track() -> None:
    client = FakeClient()
    client.track_map["6705392"] = make_track(6705392, title="Seven Nation Army")
    source = resolve(client, target("https://music.yandex.ru/album/1/track/6705392"))
    assert source.info.title == "Seven Nation Army"
    assert source.info.track_count == 1 and len(source.tracks) == 1
    assert source.info.template == DEFAULT_ALBUM_TEMPLATE


def test_resolve_multi_disc_album() -> None:
    disc1 = [make_track(i, title=f"A{i}", index=i, volume=1) for i in (1, 2, 3)]
    disc2 = [make_track(i + 10, title=f"B{i}", index=i, volume=2) for i in (1, 2)]
    client = FakeClient()
    client.album_map["500"] = make_album(500, [disc1, disc2])

    source = resolve(client, target("https://music.yandex.ru/album/500"))
    assert source.info.title == "Elephant" and source.info.track_count == 5
    assert [t.track_id for t in source.tracks] == ["1", "2", "3", "11", "12"]

    last = source.tracks[-1]
    assert (last.meta.disc, last.meta.disc_count, last.meta.max_number) == (2, 2, 3)
    assert (last.tags.track_total, last.tags.disc_total) == (2, 2)
    assert build_path(DEFAULT_ALBUM_TEMPLATE, last.meta).parts == (
        "The White Stripes",
        "Elephant",
        "2.02 - B2",
    )


def test_album_not_found() -> None:
    with pytest.raises(ResolveError, match="Альбом не найден"):
        resolve(FakeClient(), target("https://music.yandex.ru/album/404"))


# --- артист -----------------------------------------------------------------------


def test_resolve_artist_pages_and_progress() -> None:
    client = FakeClient()
    client.artist_map["100"] = Artist(
        id=100, name="The White Stripes", counts=counts(99), cover=Cover(uri="c/%%")
    )
    albums = [make_album(n, [[make_track(n * 10 + i, index=i) for i in (1, 2)]]) for n in (1, 2, 3)]
    for album in albums:
        client.album_map[str(album.id)] = album
    client.artist_album_pages["100"] = [
        ArtistAlbums(albums=albums[:2], pager=Pager(total=3, page=0, per_page=2)),
        ArtistAlbums(albums=albums[2:], pager=Pager(total=3, page=1, per_page=2)),
    ]
    progress: list[tuple[int, int | None]] = []

    source = resolve(
        client, target("https://music.yandex.ru/artist/100"), lambda d, t: progress.append((d, t))
    )
    assert source.info.title == "The White Stripes"
    assert source.info.cover_url == "https://c/1000x1000"
    assert len(source.tracks) == 6 and source.info.track_count == 6
    assert source.info.album_count == 3
    # Первый запрос — из заголовка (число альбомов), дальше постраничный список.
    assert [c for c in client.calls if c[0] == "artists_direct_albums"] == [
        ("artists_direct_albums", "100", 0),
        ("artists_direct_albums", "100", 0),
        ("artists_direct_albums", "100", 1),
    ]
    assert progress[0] == (0, 6) and progress[-1] == (6, 6)


def test_preview_artist_shows_album_count_not_server_track_count() -> None:
    client = FakeClient()
    # Сервер считает 3 трека (с участием в чужих релизах), а альбомов у артиста 2.
    client.artist_map["100"] = Artist(id=100, name="X", counts=counts(3))
    client.artist_album_pages["100"] = [
        ArtistAlbums(albums=[make_album(1, [[]])], pager=Pager(total=2, page=0, per_page=1))
    ]
    info = preview(client, target("https://music.yandex.ru/artist/100"))
    assert info.album_count == 2
    assert info.track_count is None
    # Альбомы целиком не загружаются.
    assert [c[0] for c in client.calls] == ["artists", "artists_direct_albums"]


def test_preview_artist_without_albums() -> None:
    client = FakeClient()
    client.artist_map["100"] = Artist(id=100, name="X")
    assert preview(client, target("https://music.yandex.ru/artist/100")).album_count is None


# --- плейлисты --------------------------------------------------------------------

LIKED_UUID = "lk.72973e7e-d35e-4c3b-949e-71c051ed418a"
PLAIN_UUID = "ab371522-e4ab-461a-9aca-ff2137b946bf"


def make_playlist(owner_uid: int, shorts: list[TrackShort], title: str = "Мне нравится"):
    return Playlist(
        cover=Cover(type="mosaic", items_uri=["m/%%"]),
        owner=User(uid=owner_uid, name="Петя" if owner_uid == OTHER else "Я"),
        kind=3,
        title=title,
        track_count=len(shorts),
        tracks=shorts,
    )


def test_liked_playlist_of_other_user_gets_owner_name() -> None:
    client = FakeClient()
    shorts = [TrackShort(id=i, timestamp="t", track=make_track(i)) for i in (3, 1, 2)]
    client.uuid_playlists[LIKED_UUID] = make_playlist(OTHER, shorts)

    source = resolve(client, target(f"https://music.yandex.ru/playlists/{LIKED_UUID}"))
    assert source.info.title == "Мне нравится (Петя)"
    assert source.info.template == DEFAULT_PLAYLIST_TEMPLATE
    assert source.info.cover_url == "https://m/1000x1000"
    # Порядок как на сервере.
    assert [t.track_id for t in source.tracks] == ["3", "1", "2"]
    assert build_path(DEFAULT_PLAYLIST_TEMPLATE, source.tracks[0].meta).parts == (
        "Мне нравится (Петя)",
        "The White Stripes - Song",
    )


def test_own_liked_playlist_keeps_title() -> None:
    client = FakeClient(me_uid=ME)
    client.uuid_playlists[LIKED_UUID] = make_playlist(ME, [])
    assert preview(client, target(f"https://music.yandex.ru/playlists/{LIKED_UUID}")).title == (
        "Мне нравится"
    )


def test_plain_playlist_of_other_user_keeps_title() -> None:
    client = FakeClient()
    client.uuid_playlists[PLAIN_UUID] = make_playlist(OTHER, [], title="Дорога")
    assert preview(client, target(f"https://music.yandex.ru/playlists/{PLAIN_UUID}")).title == (
        "Дорога"
    )


def test_playlist_missing_tracks_are_fetched_in_order() -> None:
    client = FakeClient()
    for i in range(1, 121):
        client.track_map[str(i)] = make_track(i, title=f"T{i}")
    shorts = [TrackShort(id=i, timestamp="t") for i in range(120, 0, -1)]
    shorts[0] = TrackShort(id=120, timestamp="t", track=make_track(120, title="inline"))
    client.uuid_playlists[PLAIN_UUID] = make_playlist(OTHER, shorts, title="Big")

    source = resolve(client, target(f"https://music.yandex.ru/playlists/{PLAIN_UUID}"))
    assert [t.track_id for t in source.tracks] == [str(i) for i in range(120, 0, -1)]
    assert source.tracks[0].meta.title == "inline"
    batches = [c[1] for c in client.calls if c[0] == "tracks"]
    assert [len(b) for b in batches] == [50, 50, 19]


def test_playlist_without_track_list_uses_owner_and_kind() -> None:
    client = FakeClient()
    empty = make_playlist(OTHER, [], title="P")
    empty.track_count = 2
    client.uuid_playlists[PLAIN_UUID] = empty
    full = make_playlist(
        OTHER, [TrackShort(id=i, timestamp="t", track=make_track(i)) for i in (5, 6)]
    )
    client.user_playlists[("3", str(OTHER))] = full

    source = resolve(client, target(f"https://music.yandex.ru/playlists/{PLAIN_UUID}"))
    assert [t.track_id for t in source.tracks] == ["5", "6"]


def test_user_playlist_link() -> None:
    client = FakeClient()
    client.user_playlists[("3", "Some.User")] = make_playlist(
        OTHER, [TrackShort(id=1, timestamp="t", track=make_track(1))], title="Old"
    )
    source = resolve(client, target("https://music.yandex.ru/users/Some.User/playlists/3"))
    assert source.info.title == "Old" and len(source.tracks) == 1


def test_preview_playlist_does_not_fetch_tracks() -> None:
    client = FakeClient()
    client.uuid_playlists[PLAIN_UUID] = make_playlist(
        OTHER, [TrackShort(id=1, timestamp="t")], title="P"
    )
    preview(client, target(f"https://music.yandex.ru/playlists/{PLAIN_UUID}"))
    assert [c[0] for c in client.calls] == ["playlist"]


def test_playlist_not_found() -> None:
    with pytest.raises(ResolveError, match="Плейлист не найден"):
        resolve(FakeClient(), target(f"https://music.yandex.ru/playlists/{PLAIN_UUID}"))


# --- ошибки -----------------------------------------------------------------------


def test_unauthorized_becomes_auth_error() -> None:
    client = FakeClient()
    client.raise_on["albums_with_tracks"] = UnauthorizedError("bad token")
    with pytest.raises(AuthError):
        resolve(client, target("https://music.yandex.ru/album/1"))


def test_network_error_becomes_resolve_error() -> None:
    client = FakeClient()
    client.raise_on["tracks"] = TimedOutError()
    with pytest.raises(ResolveNetworkError, match="Ошибка сети"):
        resolve(client, target("https://music.yandex.ru/track/1"))
    assert issubclass(ResolveNetworkError, ResolveError)


# --- предпросмотр -------------------------------------------------------------------


def test_preview_album_has_year() -> None:
    client = FakeClient()
    client.album_map["500"] = make_album(500, [[make_track(1)]])
    info = preview(client, target("https://music.yandex.ru/album/500"))
    assert (info.subtitle, info.year, info.track_count) == ("The White Stripes", 2003, 1)
    assert info.album_title is None


def test_preview_track_has_album_and_year() -> None:
    client = FakeClient()
    client.track_map["7"] = make_track(7, title="Seven Nation Army")
    info = preview(client, target("https://music.yandex.ru/track/7"))
    assert (info.album_title, info.year) == ("Elephant", 2003)


def test_resized_cover_url() -> None:
    big = cover_url("avatars.yandex.net/get-music-content/a/%%")
    assert (
        resized_cover_url(big, "200x200")
        == "https://avatars.yandex.net/get-music-content/a/200x200"
    )
    assert resized_cover_url("https://x/other.jpg", "200x200") == "https://x/other.jpg"


# --- client.py --------------------------------------------------------------------


def test_create_client_requires_token() -> None:
    with pytest.raises(AuthError, match="не указан"):
        create_client("   ")


def test_create_client_bad_token(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_init(self: Client) -> Client:
        raise UnauthorizedError("bad")

    monkeypatch.setattr(client_module.Client, "init", fail_init)
    with pytest.raises(AuthError, match="недействителен"):
        create_client("token")


# --- даты-заглушки ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        # реальный случай: альбом 20353 «The Dethalbum»
        ({"year": 1899, "release_date": "1899-12-31T00:00:00+03:00"}, (None, None)),
        ({"year": 1900, "release_date": "1900-01-01"}, (None, None)),
        ({"year": 2007, "release_date": "2007-09-25T00:00:00+04:00"}, (2007, "2007-09-25")),
        ({"year": 2007}, (2007, None)),
        # запасные поля
        ({"year": 1899, "original_release_year": 2007}, (2007, None)),
        ({"year": None, "start_date": "2007-09-25T00:00:00+04:00"}, (2007, None)),
        ({"year": 1899, "original_release_year": 1899, "start_date": "1899-12-31"}, (None, None)),
        # дата не совпадает с годом — не пишем, чтобы не было «2007» и «1899-12-31» сразу
        ({"year": 1899, "original_release_year": 2007, "release_date": "1899-12-31"}, (2007, None)),
        ({"year": 2007, "release_date": "2010-01-01"}, (2007, None)),
        # мусор и будущее
        ({"year": 2999, "release_date": "2999-01-01"}, (None, None)),
        ({"year": 2007, "release_date": "not-a-date"}, (2007, None)),
        ({"year": 2007, "release_date": "2007-13-45"}, (2007, None)),
    ],
)
def test_album_dates(fields: dict, expected: tuple) -> None:
    assert album_dates(Album(id=1, **fields)) == expected


def test_album_dates_without_album() -> None:
    assert album_dates(None) == (None, None)


def test_placeholder_date_not_in_tags_or_path() -> None:
    album = make_album(500, [[make_track(1, title="Murmaider")]])
    album.year, album.release_date = 1899, "1899-12-31T00:00:00+03:00"
    resolved = convert_track(album.volumes[0][0], album=album, volumes=album.volumes)
    assert resolved.tags.year is None and resolved.tags.release_date is None
    assert resolved.tags.date_text is None
    assert build_path("{year} - {album}/{title}", resolved.meta).parts == (
        "Unknown Year - Elephant",
        "Murmaider",
    )
