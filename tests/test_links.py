import pytest

from yandex_music_downloader_ui.core.links import LinkError, Target, TargetKind, parse_link

LIKED_OTHER = "lk.72973e7e-d35e-4c3b-949e-71c051ed418a"
LIKED_OWN = "lk.ab371522-e4ab-461a-9aca-ff2137b946bf"


# Реальные ссылки, присланные пользователем.
@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            f"http://music.yandex.ru/playlists/{LIKED_OTHER}?utm_source=web&utm_medium=copy_link",
            Target(TargetKind.PLAYLIST, LIKED_OTHER),
        ),
        (
            f"https://music.yandex.ru/playlists/{LIKED_OWN}",
            Target(TargetKind.PLAYLIST, LIKED_OWN),
        ),
        ("https://music.yandex.ru/artist/19102279", Target(TargetKind.ARTIST, "19102279")),
        ("https://music.yandex.ru/album/20353", Target(TargetKind.ALBUM, "20353")),
        (
            "https://music.yandex.ru/album/44392334/track/156935301",
            Target(TargetKind.TRACK, "156935301"),
        ),
    ],
)
def test_real_links(url: str, expected: Target) -> None:
    assert parse_link(url) == expected


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://music.yandex.ru/track/6705392", Target(TargetKind.TRACK, "6705392")),
        # без схемы, www, другие домены, слэш в конце, якорь
        ("music.yandex.ru/album/20353", Target(TargetKind.ALBUM, "20353")),
        ("https://www.music.yandex.com/album/20353/", Target(TargetKind.ALBUM, "20353")),
        ("https://music.yandex.kz/album/20353#top", Target(TargetKind.ALBUM, "20353")),
        ("  https://music.yandex.ru/album/20353  ", Target(TargetKind.ALBUM, "20353")),
        # вкладки артиста
        ("https://music.yandex.ru/artist/19102279/albums", Target(TargetKind.ARTIST, "19102279")),
        ("https://music.yandex.ru/artist/19102279/tracks", Target(TargetKind.ARTIST, "19102279")),
        # плейлист без префикса и в верхнем регистре
        (
            "https://music.yandex.ru/playlists/AB371522-E4AB-461A-9ACA-FF2137B946BF",
            Target(TargetKind.PLAYLIST, "ab371522-e4ab-461a-9aca-ff2137b946bf"),
        ),
        # старый вид: логин сохраняется как есть
        (
            "https://music.yandex.ru/users/Some.User/playlists/3",
            Target(TargetKind.PLAYLIST, "3", owner="Some.User"),
        ),
    ],
)
def test_link_variants(url: str, expected: Target) -> None:
    assert parse_link(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "https://example.com/album/20353",
        "https://music.yandex.ru.evil.com/album/20353",
        "https://yandex.ru/album/20353",
        "https://music.yandex.ru/",
        "https://music.yandex.ru/album/abc",
        "https://music.yandex.ru/album/20353/track/",
        "https://music.yandex.ru/playlists/not-a-uuid",
        "https://music.yandex.ru/users/someone/playlists",
        "https://music.yandex.ru/search?text=hello",
        "20353",
    ],
)
def test_rejected_links(url: str) -> None:
    with pytest.raises(LinkError):
        parse_link(url)


def test_liked_playlist_flag() -> None:
    assert parse_link(f"https://music.yandex.ru/playlists/{LIKED_OTHER}").is_liked_playlist
    plain = parse_link("https://music.yandex.ru/playlists/ab371522-e4ab-461a-9aca-ff2137b946bf")
    assert not plain.is_liked_playlist
    assert not parse_link("https://music.yandex.ru/album/20353").is_liked_playlist


def test_link_error_is_value_error() -> None:
    assert issubclass(LinkError, ValueError)


@pytest.mark.parametrize(
    "url",
    [
        "https://music.yandex.ru/album/20353",
        "https://music.yandex.ru/track/6705392",
        "https://music.yandex.ru/artist/19102279",
        "https://music.yandex.ru/playlists/lk.ab371522-e4ab-461a-9aca-ff2137b946bf",
        "https://music.yandex.ru/users/some.user/playlists/3",
    ],
)
def test_web_url_round_trip(url: str) -> None:
    target = parse_link(url)
    assert target.web_url == url
    assert parse_link(target.web_url) == target


def test_web_url_for_track_in_album_and_other_domain() -> None:
    assert parse_link("music.yandex.kz/album/1/track/2?x=1").web_url == (
        "https://music.yandex.ru/track/2"
    )
