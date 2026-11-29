import pytest

from yandex_music_downloader_ui.core.formats import (
    REQUESTED_CODECS,
    Container,
    FormatMismatchError,
    UnsupportedCodecError,
    check_data,
    detect_container,
    format_for_codec,
)

FLAC_BYTES = b"fLaC\x00\x00\x00\x22"
MP4_BYTES = b"\x00\x00\x00\x20ftypM4A \x00\x00\x00\x00"
MP3_ID3_BYTES = b"ID3\x03\x00\x00\x00\x00\x00\x00"
MP3_FRAME_BYTES = b"\xff\xfb\x90\x00\x00\x00"


@pytest.mark.parametrize(
    ("codec", "container", "extension", "lossless"),
    [
        ("flac", Container.FLAC, ".flac", True),
        ("flac-mp4", Container.MP4, ".m4a", True),
        ("aac-mp4", Container.MP4, ".m4a", False),
        ("he-aac-mp4", Container.MP4, ".m4a", False),
        ("mp3", Container.MP3, ".mp3", False),
    ],
)
def test_format_for_codec(codec: str, container: Container, extension: str, lossless: bool) -> None:
    fmt = format_for_codec(codec)
    assert (fmt.codec, fmt.container, fmt.extension, fmt.lossless) == (
        codec,
        container,
        extension,
        lossless,
    )


@pytest.mark.parametrize("codec", ["aac", "he-aac", "opus", ""])
def test_unsupported_codecs(codec: str) -> None:
    with pytest.raises(UnsupportedCodecError):
        format_for_codec(codec)


def test_requested_codecs_have_no_raw_aac() -> None:
    assert "aac" not in REQUESTED_CODECS
    assert "he-aac" not in REQUESTED_CODECS
    assert set(REQUESTED_CODECS) == {"flac", "flac-mp4", "aac-mp4", "he-aac-mp4", "mp3"}


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (FLAC_BYTES, Container.FLAC),
        (MP4_BYTES, Container.MP4),
        (MP3_ID3_BYTES, Container.MP3),
        (MP3_FRAME_BYTES, Container.MP3),
        (b"\x12\x34garbage", None),
        (b"", None),
        (b"\xff", None),
    ],
)
def test_detect_container(data: bytes, expected: Container | None) -> None:
    assert detect_container(data) is expected


def test_check_data_accepts_matching_format() -> None:
    check_data(MP4_BYTES, format_for_codec("flac-mp4"))
    check_data(FLAC_BYTES, format_for_codec("flac"))
    check_data(MP3_ID3_BYTES, format_for_codec("mp3"))


def test_check_data_rejects_garbage() -> None:
    with pytest.raises(FormatMismatchError, match="расшифровка"):
        check_data(b"\x8a\x13\x00encrypted", format_for_codec("flac-mp4"))


def test_check_data_rejects_other_container() -> None:
    with pytest.raises(FormatMismatchError, match="mp3"):
        check_data(MP3_ID3_BYTES, format_for_codec("aac-mp4"))
