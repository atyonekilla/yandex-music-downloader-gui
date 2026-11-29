"""Тесты записи тегов.

FLAC и MP3 собираются прямо в тестах (заголовок и тишина). Для MP4 вручную собрать
файл сложно, поэтому используются реальные файлы из ``downloads/``, оставшиеся после
``scripts/check_library.py``. Если их нет, MP4-тесты пропускаются.
"""

import shutil
import struct
from pathlib import Path

import pytest
from mutagen.flac import FLAC
from mutagen.id3 import ID3
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4

from yandex_music_downloader_ui.core.formats import Container
from yandex_music_downloader_ui.core.tagging import Cover, ImageMime, TrackTags, write_tags

DOWNLOADS = Path(__file__).resolve().parent.parent / "downloads"

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64

TAGS = TrackTags(
    title="Всё ещё люди",
    artists=("Бюро", "Сестра Петра"),
    album="Альбом ёЁ",
    album_artists=("Бюро",),
    year=2024,
    release_date="2024-03-01",
    number=3,
    track_total=12,
    disc=1,
    disc_total=2,
    genre="rock",
    url="https://music.yandex.ru/album/1/track/2",
    cover=Cover.from_bytes(JPEG),
)


# --- генерация файлов ---------------------------------------------------------


def make_flac(path: Path) -> Path:
    sample_rate, channels, bits = 44100, 2, 16
    packed = (sample_rate << 44) | ((channels - 1) << 41) | ((bits - 1) << 36)
    body = struct.pack(">HH", 4096, 4096) + b"\0" * 6 + packed.to_bytes(8, "big") + b"\0" * 16
    path.write_bytes(b"fLaC" + bytes([0x80]) + len(body).to_bytes(3, "big") + body)
    return path


def make_mp3(path: Path) -> Path:
    frame = b"\xff\xfb\x90\x00" + b"\0" * 413  # MPEG-1 Layer III, 128 кбит/с, 44.1 кГц
    path.write_bytes(frame * 20)
    return path


def copy_downloaded_mp4(tmp_path: Path, codec: str) -> Path:
    """Копия реального .m4a нужного кодека из downloads/ (``fLaC`` или ``mp4a``)."""
    for source in sorted(DOWNLOADS.glob("*.m4a")):
        if MP4(source).info.codec.startswith(codec):
            return Path(shutil.copy(source, tmp_path / source.name))
    pytest.skip(f"В downloads/ нет .m4a с кодеком {codec} (запустите scripts/check_library.py)")


# --- Cover ----------------------------------------------------------------------


def test_cover_from_bytes() -> None:
    assert Cover.from_bytes(JPEG).mime is ImageMime.JPEG
    assert Cover.from_bytes(PNG).mime is ImageMime.PNG
    with pytest.raises(ValueError):
        Cover.from_bytes(b"GIF89a")


def test_text_helpers() -> None:
    assert TAGS.artist_text == "Бюро, Сестра Петра"
    assert TrackTags().artist_text is None
    assert TrackTags(year=2003).date_text == "2003"
    assert TrackTags(year=2003, release_date="2003-03-01").date_text == "2003-03-01"


# --- FLAC -----------------------------------------------------------------------


def test_flac_tags(tmp_path: Path) -> None:
    path = make_flac(tmp_path / "t.flac")
    write_tags(path, Container.FLAC, TAGS)

    audio = FLAC(path)
    assert audio["TITLE"] == ["Всё ещё люди"]
    assert audio["ARTIST"] == ["Бюро, Сестра Петра"]
    assert audio["ALBUMARTIST"] == ["Бюро"]
    assert audio["ALBUM"] == ["Альбом ёЁ"]
    assert audio["DATE"] == ["2024-03-01"]
    assert audio["TRACKNUMBER"] == ["3"] and audio["TRACKTOTAL"] == ["12"]
    assert audio["DISCNUMBER"] == ["1"] and audio["DISCTOTAL"] == ["2"]
    assert audio["GENRE"] == ["rock"]
    assert audio["COMMENT"] == [TAGS.url]
    assert len(audio.pictures) == 1
    assert audio.pictures[0].data == JPEG and audio.pictures[0].mime == "image/jpeg"


def test_flac_rewrite_does_not_duplicate_and_removes_missing(tmp_path: Path) -> None:
    path = make_flac(tmp_path / "t.flac")
    write_tags(path, Container.FLAC, TAGS)
    write_tags(path, Container.FLAC, TrackTags(title="New", cover=Cover.from_bytes(PNG)))

    audio = FLAC(path)
    assert audio["TITLE"] == ["New"]
    assert "ARTIST" not in audio and "GENRE" not in audio
    assert len(audio.pictures) == 1 and audio.pictures[0].mime == "image/png"


# --- MP3 ------------------------------------------------------------------------


def test_mp3_tags_id3v23(tmp_path: Path) -> None:
    path = make_mp3(tmp_path / "t.mp3")
    write_tags(path, Container.MP3, TAGS)

    tags = ID3(path)
    assert tags.version == (2, 3, 0)
    assert tags["TIT2"].text == ["Всё ещё люди"]
    assert tags["TPE1"].text == ["Бюро, Сестра Петра"]
    assert tags["TPE2"].text == ["Бюро"]
    assert tags["TALB"].text == ["Альбом ёЁ"]
    assert tags["TRCK"].text == ["3/12"]
    assert tags["TPOS"].text == ["1/2"]
    assert tags["TCON"].text == ["rock"]
    assert tags["WOAF"].url == TAGS.url
    # mutagen при чтении собирает дату обратно в TDRC, поэтому смотрим и на сами байты.
    assert str(tags["TDRC"].text[0]).startswith("2024")
    covers = tags.getall("APIC")
    assert len(covers) == 1 and covers[0].data == JPEG and covers[0].mime == "image/jpeg"
    # Звук не испорчен.
    assert MP3(path).info.sample_rate == 44100


def test_mp3_file_contains_only_id3v23_frames(tmp_path: Path) -> None:
    path = make_mp3(tmp_path / "t.mp3")
    write_tags(path, Container.MP3, TAGS)
    raw = path.read_bytes()[:8192]

    assert raw[:4] == b"ID3\x03"  # заголовок версии 2.3
    assert b"TYER" in raw  # год в кадре версии 2.3
    assert b"TDRC" not in raw  # кадра версии 2.4 в файле нет
    title = raw.index(b"TIT2")
    assert raw[title + 10] == 1  # кодировка текста UTF-16


def test_mp3_rewrite_does_not_duplicate(tmp_path: Path) -> None:
    path = make_mp3(tmp_path / "t.mp3")
    write_tags(path, Container.MP3, TAGS)
    write_tags(path, Container.MP3, TrackTags(title="New", cover=Cover.from_bytes(PNG)))

    tags = ID3(path)
    assert tags["TIT2"].text == ["New"]
    assert "TPE1" not in tags and "WOAF" not in tags
    covers = tags.getall("APIC")
    assert len(covers) == 1 and covers[0].mime == "image/png"


def test_mp3_without_optional_values(tmp_path: Path) -> None:
    path = make_mp3(tmp_path / "t.mp3")
    write_tags(path, Container.MP3, TrackTags(title="Only title", number=5))
    tags = ID3(path)
    assert tags["TRCK"].text == ["5"]
    assert "APIC" not in tags and "TPOS" not in tags


# --- MP4 (реальные файлы из downloads/) ---------------------------------------


@pytest.mark.parametrize("codec", ["fLaC", "mp4a"])
def test_mp4_tags(tmp_path: Path, codec: str) -> None:
    path = copy_downloaded_mp4(tmp_path, codec)
    before = MP4(path)
    had_smpb = before.tags is not None and "----:com.apple.iTunes:iTunSMPB" in before.tags
    length = before.info.length

    write_tags(path, Container.MP4, TAGS)

    audio = MP4(path)
    t = audio.tags
    assert t is not None
    assert t["\xa9nam"] == ["Всё ещё люди"]
    assert t["\xa9ART"] == ["Бюро, Сестра Петра"]
    assert t["aART"] == ["Бюро"]
    assert t["\xa9alb"] == ["Альбом ёЁ"]
    assert t["\xa9day"] == ["2024-03-01"]
    assert t["trkn"] == [(3, 12)] and t["disk"] == [(1, 2)]
    assert t["\xa9gen"] == ["rock"]
    assert t["\xa9cmt"] == [TAGS.url]
    assert len(t["covr"]) == 1 and bytes(t["covr"][0]) == JPEG
    # Служебные данные и звук не тронуты.
    if had_smpb:
        assert "----:com.apple.iTunes:iTunSMPB" in t
    assert audio.info.codec.startswith(codec)
    assert audio.info.length == pytest.approx(length)


def test_mp4_rewrite_does_not_duplicate(tmp_path: Path) -> None:
    path = copy_downloaded_mp4(tmp_path, "fLaC")
    write_tags(path, Container.MP4, TAGS)
    write_tags(path, Container.MP4, TrackTags(title="New", cover=Cover.from_bytes(PNG)))

    t = MP4(path).tags
    assert t is not None
    assert t["\xa9nam"] == ["New"]
    assert "\xa9ART" not in t and "trkn" not in t
    assert len(t["covr"]) == 1 and t["covr"][0].imageformat == 14  # MP4Cover.FORMAT_PNG
