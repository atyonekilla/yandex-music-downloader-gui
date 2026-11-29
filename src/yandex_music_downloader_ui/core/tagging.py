"""Запись тегов и обложки в FLAC, MP4 (.m4a, включая FLAC внутри MP4) и MP3.

Решения:
* несколько исполнителей пишутся одной строкой через запятую: «Бюро, Сестра Петра»;
* MP3 сохраняется с ID3 версии 2.3 — её понимают все, включая Проводник Windows;
* теги дописываются, а не перезаписываются начисто: служебные записи файла
  (например, ``iTunSMPB`` для воспроизведения без пауз) сохраняются;
* повторная запись не дублирует обложку и убирает теги, у которых значение пропало.
"""

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, ID3, TALB, TCON, TDRC, TIT2, TPE1, TPE2, TPOS, TRCK, WOAF
from mutagen.id3 import Encoding as ID3Encoding
from mutagen.id3 import PictureType as ID3PictureType
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, MP4Cover

from .formats import Container

ARTIST_SEPARATOR = ", "


class ImageMime(StrEnum):
    JPEG = "image/jpeg"
    PNG = "image/png"


@dataclass(frozen=True)
class Cover:
    data: bytes
    mime: ImageMime

    @classmethod
    def from_bytes(cls, data: bytes) -> "Cover":
        """Обложка из байтов картинки. Бросает ``ValueError`` для неизвестного формата."""
        if data.startswith(b"\xff\xd8\xff"):
            return cls(data, ImageMime.JPEG)
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return cls(data, ImageMime.PNG)
        raise ValueError("Обложка не похожа ни на JPEG, ни на PNG")


@dataclass(frozen=True)
class TrackTags:
    """Что записываем в файл. Заполняется в services из объектов yandex-music.

    ``release_date`` — ``YYYY-MM-DD``; если её нет, используется ``year``.
    """

    title: str | None = None
    artists: tuple[str, ...] = ()
    album: str | None = None
    album_artists: tuple[str, ...] = ()
    year: int | None = None
    release_date: str | None = None
    number: int | None = None
    track_total: int | None = None
    disc: int | None = None
    disc_total: int | None = None
    genre: str | None = None
    url: str | None = None
    cover: Cover | None = None

    @property
    def artist_text(self) -> str | None:
        return ARTIST_SEPARATOR.join(self.artists) or None

    @property
    def album_artist_text(self) -> str | None:
        return ARTIST_SEPARATOR.join(self.album_artists) or None

    @property
    def date_text(self) -> str | None:
        return self.release_date or (str(self.year) if self.year else None)


def write_tags(path: Path, container: Container, tags: TrackTags) -> None:
    """Записывает теги в файл. Контейнер берётся из :mod:`formats`, а не из расширения."""
    writers = {
        Container.MP4: _write_mp4,
        Container.FLAC: _write_flac,
        Container.MP3: _write_mp3,
    }
    writers[container](path, tags)


def _position(number: int | None, total: int | None) -> str | None:
    if number is None:
        return None
    return f"{number}/{total}" if total else str(number)


# --- MP4 ---------------------------------------------------------------------

_MP4_COVER_FORMATS = {ImageMime.JPEG: MP4Cover.FORMAT_JPEG, ImageMime.PNG: MP4Cover.FORMAT_PNG}


def _write_mp4(path: Path, tags: TrackTags) -> None:
    audio = MP4(path)
    if audio.tags is None:
        audio.add_tags()
    t = audio.tags
    assert t is not None

    values: dict[str, object] = {
        "\xa9nam": tags.title,
        "\xa9ART": tags.artist_text,
        "aART": tags.album_artist_text,
        "\xa9alb": tags.album,
        "\xa9day": tags.date_text,
        "\xa9gen": tags.genre,
        "\xa9cmt": tags.url,
        "trkn": [(tags.number, tags.track_total or 0)] if tags.number else None,
        "disk": [(tags.disc, tags.disc_total or 0)] if tags.disc else None,
        "covr": (
            [MP4Cover(tags.cover.data, imageformat=_MP4_COVER_FORMATS[tags.cover.mime])]
            if tags.cover
            else None
        ),
    }
    for key, value in values.items():
        if value is None:
            t.pop(key, None)
        else:
            t[key] = value if isinstance(value, list) else [value]
    audio.save()


# --- FLAC --------------------------------------------------------------------


def _write_flac(path: Path, tags: TrackTags) -> None:
    audio = FLAC(path)
    if audio.tags is None:
        audio.add_tags()

    values = {
        "TITLE": tags.title,
        "ARTIST": tags.artist_text,
        "ALBUMARTIST": tags.album_artist_text,
        "ALBUM": tags.album,
        "DATE": tags.date_text,
        "GENRE": tags.genre,
        "COMMENT": tags.url,
        "TRACKNUMBER": str(tags.number) if tags.number else None,
        "TRACKTOTAL": str(tags.track_total) if tags.track_total else None,
        "DISCNUMBER": str(tags.disc) if tags.disc else None,
        "DISCTOTAL": str(tags.disc_total) if tags.disc_total else None,
    }
    for key, value in values.items():
        if value is None:
            audio.pop(key, None)
        else:
            audio[key] = [value]

    audio.clear_pictures()
    if tags.cover:
        picture = Picture()
        picture.type = ID3PictureType.COVER_FRONT
        picture.mime = tags.cover.mime.value
        picture.data = tags.cover.data
        audio.add_picture(picture)
    audio.save()


# --- MP3 ---------------------------------------------------------------------


def _write_mp3(path: Path, tags: TrackTags) -> None:
    audio = MP3(path, ID3=ID3)
    if audio.tags is None:
        audio.add_tags()
    t = audio.tags
    assert t is not None

    # В ID3 2.3 нет UTF-8, поэтому пишем UTF-16.
    enc = ID3Encoding.UTF16
    text_frames = {
        "TIT2": (TIT2, tags.title),
        "TPE1": (TPE1, tags.artist_text),
        "TPE2": (TPE2, tags.album_artist_text),
        "TALB": (TALB, tags.album),
        "TDRC": (TDRC, tags.date_text),
        "TCON": (TCON, tags.genre),
        "TRCK": (TRCK, _position(tags.number, tags.track_total)),
        "TPOS": (TPOS, _position(tags.disc, tags.disc_total)),
    }
    for frame_id, (frame_cls, value) in text_frames.items():
        t.delall(frame_id)
        if value is not None:
            t.add(frame_cls(encoding=enc, text=[value]))

    t.delall("WOAF")
    if tags.url:
        t.add(WOAF(url=tags.url))

    t.delall("APIC")
    if tags.cover:
        t.add(
            APIC(
                encoding=enc,
                mime=tags.cover.mime.value,
                type=ID3PictureType.COVER_FRONT,
                desc="",
                data=tags.cover.data,
            )
        )
    # mutagen сам не переводит кадры в 2.3: без этого TDRC (его нет в 2.3)
    # попадёт в файл как есть, и год не увидят Проводник и старые устройства.
    t.update_to_v23()
    audio.save(v2_version=3)
