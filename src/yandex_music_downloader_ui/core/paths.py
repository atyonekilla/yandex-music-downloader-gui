"""Пути к файлам: шаблон → относительный путь без расширения.

Шаблон состоит из частей через ``/`` (каждая часть — папка, последняя — имя файла)
и полей в фигурных скобках, например::

    {album_artist}/{album}/{number_padded} - {title}

Значения полей очищаются только от того, что запрещает Windows, причём запрещённые
символы заменяются на похожие разрешённые::

    "  → '        «From "X"» → «From 'X'»
    :  → « - »    «Обитель зла: Возмездие» → «Обитель зла - Возмездие» (без пробела — «-»)
    / \\ | → -     «AC/DC» → «AC-DC»
    ? *  → убрать «What?» → «What»
    < >  → ( )
    управляющие символы → убрать (табуляция и перевод строки → пробел)

Также убираются точки и пробелы в конце, а к зарезервированным именам (CON, NUL…)
добавляется «_». Всё остальное (точки внутри, ``&``, запятые, кириллица, знаки ударения)
остаётся как есть.

Расширение к результату добавляйте через :func:`with_extension`, а не
``Path.with_suffix``: у ``01 - Mr. Brightside`` суффиксом считается ``. Brightside``.
"""

import re
from dataclasses import dataclass
from pathlib import PurePath
from string import Formatter

DEFAULT_ALBUM_TEMPLATE = "{album_artist}/{album}/{number_padded} - {title}"
DEFAULT_PLAYLIST_TEMPLATE = "{playlist}/{artists} - {title}"

# Лимит на одну часть пути в байтах UTF-8: строже и Linux (255 байт),
# и Windows (255 символов UTF-16). Для имени файла резервируем место под расширение.
MAX_COMPONENT_BYTES = 255
MAX_EXTENSION_BYTES = len(".flac")

UNKNOWN_ARTIST = "Unknown Artist"
UNKNOWN_ALBUM = "Unknown Album"
UNKNOWN_TITLE = "Unknown Title"
UNKNOWN_PLAYLIST = "Unknown Playlist"
UNKNOWN_YEAR = "Unknown Year"
UNKNOWN_ID = "unknown"

FIELDS = frozenset(
    {
        "title",
        "artist",
        "artists",
        "album_artist",
        "album",
        "year",
        "number",
        "number_padded",
        "disc",
        "disc_padded",
        "playlist",
        "track_id",
        "album_id",
        "artist_id",
    }
)
_DISC_FIELDS = frozenset({"disc", "disc_padded"})

_FORBIDDEN_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

# Замены запрещённых символов на похожие разрешённые. Порядок важен:
# сначала «: » → « - », потом одиночное двоеточие.
_REPLACEMENTS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"[\t\n\r]"), " "),
    (re.compile(r"[\x00-\x1f]"), ""),
    (re.compile(r'"'), "'"),
    (re.compile(r":\s+"), " - "),
    (re.compile(r":"), "-"),
    (re.compile(r"[/\\|]"), "-"),
    (re.compile(r"[?*]"), ""),
    (re.compile(r"<"), "("),
    (re.compile(r">"), ")"),
    (re.compile(r"\s{2,}"), " "),
]
_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)


class TemplateError(ValueError):
    """Шаблон пути некорректен."""


@dataclass(frozen=True)
class TrackMeta:
    """Данные трека, нужные для пути. Заполняется в services из объектов yandex-music.

    ``title`` и ``album`` — уже с версией, например ``Song (Remastered)``.
    ``disc_count`` — сколько дисков в альбоме, ``max_number`` — сколько треков на самом
    большом диске (для ширины номера ``01``/``001``).
    """

    title: str | None = None
    artists: tuple[str, ...] = ()
    album: str | None = None
    album_artists: tuple[str, ...] = ()
    year: int | None = None
    number: int | None = None
    disc: int | None = None
    disc_count: int = 1
    max_number: int | None = None
    playlist: str | None = None
    track_id: str | None = None
    album_id: str | None = None
    artist_id: str | None = None


def template_fields(template: str) -> list[str]:
    """Поля, использованные в шаблоне, в порядке появления."""
    try:
        parsed = list(Formatter().parse(template))
    except ValueError as exc:
        raise TemplateError(f"Ошибка в фигурных скобках шаблона: {exc}") from None
    fields = []
    for _literal, name, spec, conversion in parsed:
        if name is None:
            continue
        if spec or conversion:
            raise TemplateError(f"Форматирование полей не поддерживается: {{{name}...}}")
        fields.append(name)
    return fields


def validate_template(template: str) -> None:
    """Проверяет шаблон. Бросает :class:`TemplateError` с понятным описанием."""
    normalized = template.strip().replace("\\", "/")
    if not normalized:
        raise TemplateError("Шаблон пустой")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        raise TemplateError("Шаблон должен быть относительным путём")

    parts = normalized.split("/")
    if any(not part.strip() for part in parts):
        raise TemplateError("В шаблоне есть пустая часть пути (два «/» подряд или «/» в конце)")
    if any(part.strip() in (".", "..") for part in parts):
        raise TemplateError("В шаблоне нельзя использовать «.» и «..»")

    fields = template_fields(normalized)
    if unknown := [f for f in fields if f not in FIELDS]:
        known = ", ".join(sorted(FIELDS))
        raise TemplateError(f"Неизвестные поля: {', '.join(unknown)}. Доступны: {known}")
    if not fields:
        raise TemplateError("В шаблоне нет ни одного поля, все файлы получат одно имя")


def build_path(template: str, meta: TrackMeta) -> PurePath:
    """Относительный путь без расширения. Бросает :class:`TemplateError` для плохого шаблона."""
    validate_template(template)
    normalized = template.strip().replace("\\", "/")
    has_disc_field = any(f in _DISC_FIELDS for f in template_fields(normalized))
    values = {name: _clean_value(value) for name, value in _field_values(meta, has_disc_field)}

    parts = normalized.split("/")
    cleaned = []
    for index, part in enumerate(parts):
        is_file_name = index == len(parts) - 1
        limit = MAX_COMPONENT_BYTES - (MAX_EXTENSION_BYTES if is_file_name else 0)
        cleaned.append(clean_component(part.format_map(values), limit))
    return PurePath(*cleaned)


def with_extension(path: PurePath, extension: str) -> PurePath:
    """Добавляет расширение к имени, не трогая точки внутри имени."""
    return path.with_name(path.name + extension)


def clean_component(text: str, max_bytes: int = MAX_COMPONENT_BYTES) -> str:
    """Делает строку допустимым именем файла или папки на Windows и Linux."""
    text = _replace_forbidden(text).strip(" ")
    text = _truncate_utf8(text, max_bytes)
    text = text.rstrip(". ")
    if not text:
        return "_"
    if text.split(".")[0].strip().upper() in _RESERVED_NAMES:
        text = _truncate_utf8(text, max_bytes - 1) + "_"
    return text


def _field_values(meta: TrackMeta, has_disc_field: bool) -> list[tuple[str, str]]:
    artist = meta.artists[0] if meta.artists else None
    album_artist = meta.album_artists[0] if meta.album_artists else artist

    number = str(meta.number) if meta.number is not None else "0"
    width = max(2, len(str(meta.max_number or meta.number or 0)))
    number_padded = number.zfill(width)

    disc = meta.disc or 1
    disc_padded = str(disc).zfill(max(2, len(str(meta.disc_count))))
    if meta.disc_count > 1 and not has_disc_field:
        # Без поля диска треки с разных дисков получили бы одинаковые имена.
        number, number_padded = f"{disc}.{number}", f"{disc}.{number_padded}"

    return [
        ("title", meta.title or UNKNOWN_TITLE),
        ("artist", artist or UNKNOWN_ARTIST),
        ("artists", ", ".join(meta.artists) or UNKNOWN_ARTIST),
        ("album_artist", album_artist or UNKNOWN_ARTIST),
        ("album", meta.album or UNKNOWN_ALBUM),
        ("year", str(meta.year) if meta.year else UNKNOWN_YEAR),
        ("number", number),
        ("number_padded", number_padded),
        ("disc", str(disc)),
        ("disc_padded", disc_padded),
        ("playlist", meta.playlist or UNKNOWN_PLAYLIST),
        ("track_id", meta.track_id or UNKNOWN_ID),
        ("album_id", meta.album_id or UNKNOWN_ID),
        ("artist_id", meta.artist_id or UNKNOWN_ID),
    ]


def _clean_value(value: str) -> str:
    # Разделители внутри значения не должны создавать новые папки: «AC/DC» → «AC-DC».
    return _replace_forbidden(value).strip()


def _replace_forbidden(text: str) -> str:
    for pattern, replacement in _REPLACEMENTS:
        text = pattern.sub(replacement, text)
    # Страховка: если что-то запрещённое осталось, оно станет «_».
    return _FORBIDDEN_RE.sub("_", text)


def _truncate_utf8(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", errors="ignore")
