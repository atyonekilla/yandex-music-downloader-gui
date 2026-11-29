"""Форматы аудиофайлов: кодек из ответа сервера → контейнер и расширение.

Сервер не всегда соблюдает запрошенный список кодеков, поэтому формат
определяем по фактическому ``codec`` из ответа и дополнительно сверяем
с первыми байтами файла (:func:`check_data`).
"""

from dataclasses import dataclass
from enum import StrEnum


class Container(StrEnum):
    FLAC = "flac"
    MP4 = "mp4"
    MP3 = "mp3"


@dataclass(frozen=True)
class AudioFormat:
    codec: str
    container: Container
    extension: str
    lossless: bool


class UnsupportedCodecError(ValueError):
    """Сервер прислал кодек, который мы не умеем сохранять с тегами."""


class FormatMismatchError(ValueError):
    """Содержимое файла не совпадает с заявленным форматом (битый или не расшифрован)."""


_FORMATS = {
    f.codec: f
    for f in (
        AudioFormat("flac", Container.FLAC, ".flac", lossless=True),
        AudioFormat("flac-mp4", Container.MP4, ".m4a", lossless=True),
        AudioFormat("aac-mp4", Container.MP4, ".m4a", lossless=False),
        AudioFormat("he-aac-mp4", Container.MP4, ".m4a", lossless=False),
        AudioFormat("mp3", Container.MP3, ".mp3", lossless=False),
    )
}

# Кодеки, которые просим у сервера. «Голые» aac/he-aac не просим: в них почти
# не записать теги.
REQUESTED_CODECS: tuple[str, ...] = tuple(_FORMATS)


def format_for_codec(codec: str) -> AudioFormat:
    try:
        return _FORMATS[codec]
    except KeyError:
        raise UnsupportedCodecError(f"Неподдерживаемый кодек: {codec!r}") from None


def detect_container(data: bytes) -> Container | None:
    """Определяет контейнер по первым байтам. ``None`` — не похоже на аудиофайл."""
    if data.startswith(b"fLaC"):
        return Container.FLAC
    if data[4:8] == b"ftyp":
        return Container.MP4
    if data.startswith(b"ID3"):
        return Container.MP3
    # Кадр MPEG audio без ID3: 11 бит синхронизации подряд.
    if len(data) >= 2 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0:
        return Container.MP3
    return None


def check_data(data: bytes, audio_format: AudioFormat) -> None:
    """Бросает :class:`FormatMismatchError`, если байты не похожи на заявленный формат."""
    actual = detect_container(data)
    if actual is None:
        raise FormatMismatchError(
            "Файл не похож на аудио: возможно, не сработала расшифровка или файл повреждён"
        )
    if actual is not audio_format.container:
        raise FormatMismatchError(
            f"Сервер заявил {audio_format.codec}, а файл похож на {actual.value}"
        )
