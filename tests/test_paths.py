from pathlib import PurePath

import pytest

from yandex_music_downloader_ui.core.paths import (
    DEFAULT_ALBUM_TEMPLATE,
    DEFAULT_PLAYLIST_TEMPLATE,
    MAX_COMPONENT_BYTES,
    MAX_EXTENSION_BYTES,
    TemplateError,
    TrackMeta,
    build_path,
    clean_component,
    validate_template,
    with_extension,
)

ELEPHANT = TrackMeta(
    title="Seven Nation Army",
    artists=("The White Stripes",),
    album="Elephant",
    album_artists=("The White Stripes",),
    year=2003,
    number=1,
    disc=1,
    max_number=14,
    track_id="6705392",
    album_id="11644078",
)


def parts(path: PurePath) -> tuple[str, ...]:
    return path.parts


# --- шаблоны по умолчанию ---------------------------------------------------


def test_default_album_template() -> None:
    assert parts(build_path(DEFAULT_ALBUM_TEMPLATE, ELEPHANT)) == (
        "The White Stripes",
        "Elephant",
        "01 - Seven Nation Army",
    )


def test_default_playlist_template_joins_all_artists() -> None:
    meta = TrackMeta(
        title="Всё ещё люди", artists=("Бюро", "Сестра Петра"), playlist="Мне нравится"
    )
    assert parts(build_path(DEFAULT_PLAYLIST_TEMPLATE, meta)) == (
        "Мне нравится",
        "Бюро, Сестра Петра - Всё ещё люди",
    )


def test_padding_follows_largest_disc() -> None:
    meta = TrackMeta(title="T", number=7, max_number=120)
    assert build_path("{number_padded}", meta).name == "007"
    assert build_path("{number}", meta).name == "7"


def test_backslash_separator_in_template() -> None:
    assert parts(build_path(r"{album_artist}\{album}\{title}", ELEPHANT)) == (
        "The White Stripes",
        "Elephant",
        "Seven Nation Army",
    )


# --- многодисковые альбомы --------------------------------------------------


def test_multi_disc_without_disc_field_prefixes_number() -> None:
    meta = TrackMeta(title="T", number=3, disc=2, disc_count=2, max_number=12)
    assert build_path("{number_padded} - {title}", meta).name == "2.03 - T"
    assert build_path("{number} - {title}", meta).name == "2.3 - T"


def test_multi_disc_with_disc_field_keeps_number() -> None:
    meta = TrackMeta(title="T", number=3, disc=2, disc_count=2, max_number=12)
    assert parts(build_path("CD{disc}/{number_padded} - {title}", meta)) == ("CD2", "03 - T")
    assert build_path("{disc_padded}-{number_padded}", meta).name == "02-03"


def test_single_disc_has_no_prefix() -> None:
    assert build_path("{number_padded}", ELEPHANT).name == "01"


# --- очистка ----------------------------------------------------------------


def test_soft_cleaning_keeps_allowed_characters() -> None:
    meta = TrackMeta(title="Mr. Brightside", artists=("Rock & Roll, Inc.",), album="It's (Live)!")
    assert parts(build_path("{artist}/{album}/{title}", meta)) == (
        "Rock & Roll, Inc",  # точка в конце части пути убрана
        "It's (Live)!",
        "Mr. Brightside",
    )


def test_slash_in_value_does_not_create_folders() -> None:
    meta = TrackMeta(title="Back in Black", artists=("AC/DC",), album="Back\\in")
    assert parts(build_path("{artist}/{album}/{title}", meta)) == (
        "AC-DC",
        "Back-in",
        "Back in Black",
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('What? "Yes": <No> | *', "What 'Yes' - (No) -"),
        ("Tab\there", "Tab here"),
        ("Line\nbreak\x07bell", "Line breakbell"),
        # реальные названия из «Мне нравится»
        (
            'Sign Of The Times (From "Project Hail Mary") (Epic Version)',
            "Sign Of The Times (From 'Project Hail Mary') (Epic Version)",
        ),
        (
            "Flying Through the Air (из фильма «Обитель зла: Возмездие»)",
            "Flying Through the Air (из фильма «Обитель зла - Возмездие»)",
        ),
        ("12:30", "12-30"),
        ("AC/DC", "AC-DC"),
        ("Who? Me", "Who Me"),
        ("A ? B", "A B"),
        ("Сестра́ Петра́", "Сестра́ Петра́"),
        ("Vol.", "Vol"),
        ("Vol. ...", "Vol"),
        ("  spaces  ", "spaces"),
        ("...", "_"),
        ("", "_"),
        ("CON", "CON_"),
        ("nul", "nul_"),
        ("Com1.txt", "Com1.txt_"),
        ("CON - Song", "CON - Song"),
        ("Console", "Console"),
        ("Кириллица ёЁ", "Кириллица ёЁ"),
    ],
)
def test_clean_component(raw: str, expected: str) -> None:
    assert clean_component(raw) == expected


def test_empty_values_use_english_fallbacks() -> None:
    assert parts(
        build_path("{album_artist}/{album}/{year}/{number_padded} - {title}", TrackMeta())
    ) == (
        "Unknown Artist",
        "Unknown Album",
        "Unknown Year",
        "00 - Unknown Title",
    )
    assert build_path("{playlist}", TrackMeta()).name == "Unknown Playlist"
    assert build_path("{track_id}", TrackMeta()).name == "unknown"


def test_album_artist_falls_back_to_track_artist() -> None:
    meta = TrackMeta(title="T", artists=("Solo",))
    assert build_path("{album_artist}", meta).name == "Solo"


def test_value_that_cleans_to_nothing() -> None:
    meta = TrackMeta(title="???", album="...")
    assert parts(build_path("{album}/{title}", meta)) == ("_", "_")


# --- длина ------------------------------------------------------------------


def test_long_cyrillic_title_is_truncated_without_breaking_characters() -> None:
    meta = TrackMeta(title="Я" * 300, album="Ж" * 300)
    album, name = parts(build_path("{album}/{title}", meta))
    assert len(album.encode("utf-8")) <= MAX_COMPONENT_BYTES
    assert len(name.encode("utf-8")) <= MAX_COMPONENT_BYTES - MAX_EXTENSION_BYTES
    assert set(album) == {"Ж"} and set(name) == {"Я"}
    full = with_extension(PurePath(name), ".flac").name
    assert len(full.encode("utf-8")) <= MAX_COMPONENT_BYTES


def test_truncation_does_not_leave_trailing_dot() -> None:
    title = "a" * (MAX_COMPONENT_BYTES - MAX_EXTENSION_BYTES - 1) + ". tail"
    name = build_path("{title}", TrackMeta(title=title)).name
    assert not name.endswith((".", " "))


# --- расширение -------------------------------------------------------------


def test_with_extension_keeps_dots_in_name() -> None:
    path = build_path("{title}", TrackMeta(title="Mr. Brightside"))
    assert with_extension(path, ".flac").name == "Mr. Brightside.flac"
    assert path.with_suffix(".flac").name != "Mr. Brightside.flac"  # почему нужен with_extension


# --- проверка шаблона -------------------------------------------------------


@pytest.mark.parametrize(
    ("template", "message"),
    [
        ("", "пустой"),
        ("   ", "пустой"),
        ("/{title}", "относительным"),
        ("C:/{title}", "относительным"),
        ("{album}//{title}", "пустая часть"),
        ("{album}/", "пустая часть"),
        ("../{title}", "«..»"),
        ("{album}/./{title}", "«..»"),
        ("{titel}", "Неизвестные поля: titel"),
        ("{title:>10}", "Форматирование"),
        ("{title!r}", "Форматирование"),
        ("{title", "фигурных скобках"),
        ("music", "нет ни одного поля"),
    ],
)
def test_invalid_templates(template: str, message: str) -> None:
    with pytest.raises(TemplateError, match=message):
        validate_template(template)
    with pytest.raises(TemplateError):
        build_path(template, ELEPHANT)


def test_literal_braces_allowed() -> None:
    assert build_path("{{x}} {title}", ELEPHANT).name == "{x} Seven Nation Army"


def test_default_templates_are_valid() -> None:
    validate_template(DEFAULT_ALBUM_TEMPLATE)
    validate_template(DEFAULT_PLAYLIST_TEMPLATE)
