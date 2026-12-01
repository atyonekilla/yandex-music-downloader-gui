"""Задания на загрузку: список треков в SQLite и продолжение после обрыва.

Порядок работы:
1. ``resolve()`` получает полный список треков.
2. :meth:`JobStore.create_job` сохраняет его вместе с настройками (папка, качество,
   шаблон) и сразу считает пути к файлам.
3. Загрузчик берёт :meth:`JobStore.tracks_to_download` и после каждого трека
   вызывает ``mark_done`` / ``mark_skipped`` / ``mark_failed``.
4. После обрыва или перезапуска шаг 3 повторяется: скачанное не трогаем.

Для продолжения не нужен ``resolver``: в базе есть всё для путей и тегов, у сервера
запрашиваются только сам файл и обложка.

Решения:
* один и тот же трек дважды в задании — качаем один раз, второй «пропущен (повтор)»;
* разные треки с одинаковым путём — ко второму « (2)», к третьему « (3)»;
* трек «скачан», а файла нет — снова «ждёт»;
* трек с ошибкой при продолжении пробуем снова, всего не больше 3 попыток;
* путь длиннее лимита Windows — название файла укорачивается, чтобы влезло;
* завершённые задания хранятся как история и удаляются только вручную.
"""

import json
import os
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path, PurePath

from ..core.links import Target, TargetKind
from ..core.paths import TrackMeta, build_path, clean_component, validate_template
from ..core.tagging import TrackTags
from .resolver import Source

SCHEMA_VERSION = 1
MAX_ATTEMPTS = 3
QUALITIES = ("lossless", "hq", "nq")
APP_DIR_NAME = "yandex-music-downloader-ui"
DB_FILE_NAME = "jobs.sqlite"

# MAX_PATH в Windows — 260 символов вместе с завершающим нулём.
WINDOWS_MAX_PATH = 259
OTHER_MAX_PATH = 4095
# Место под самое длинное расширение (.flac) и временный файл рядом.
EXTENSION_RESERVE = len(".flac")
# Если на имя файла остаётся меньше, путь не спасти укорачиванием.
MIN_FILE_NAME = 8

DUPLICATE_REASON = "Повтор: этот трек уже есть в задании"
PATH_TOO_LONG_ERROR = "Путь слишком длинный: выберите папку для загрузки покороче"


class TrackStatus(StrEnum):
    PENDING = "pending"
    DONE = "done"
    SKIPPED = "skipped"
    FAILED = "failed"


class JobState(StrEnum):
    ACTIVE = "active"
    FINISHED = "finished"
    CANCELLED = "cancelled"


class JobStoreError(Exception):
    """Ошибка базы заданий."""


@dataclass(frozen=True)
class JobTrack:
    job_id: int
    position: int
    track_id: str
    album_id: str | None
    title: str
    artists: str
    rel_path: PurePath  # без расширения, относительно папки задания
    final_path: Path | None  # с расширением, когда трек скачан
    status: TrackStatus
    attempts: int
    error: str | None
    meta: TrackMeta
    tags: TrackTags
    cover_url: str | None


@dataclass(frozen=True)
class Job:
    id: int
    target: Target
    title: str
    subtitle: str | None
    cover_url: str | None
    folder: Path
    quality: str
    template: str
    state: JobState
    created_at: str
    updated_at: str
    counts: dict[TrackStatus, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def default_db_path() -> Path:
    if os.name == "nt":
        base = Path(os.getenv("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / APP_DIR_NAME / DB_FILE_NAME


def default_max_path() -> int:
    return WINDOWS_MAX_PATH if os.name == "nt" else OTHER_MAX_PATH


_SCHEMA = """
CREATE TABLE jobs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    target_kind   TEXT NOT NULL,
    target_id     TEXT NOT NULL,
    target_owner  TEXT,
    title         TEXT NOT NULL,
    subtitle      TEXT,
    cover_url     TEXT,
    folder        TEXT NOT NULL,
    folder_key    TEXT NOT NULL,
    quality       TEXT NOT NULL,
    template      TEXT NOT NULL,
    state         TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE TABLE tracks (
    job_id        INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    position      INTEGER NOT NULL,
    track_id      TEXT NOT NULL,
    album_id      TEXT,
    title         TEXT NOT NULL,
    artists       TEXT NOT NULL,
    rel_path      TEXT NOT NULL,
    final_path    TEXT,
    status        TEXT NOT NULL,
    attempts      INTEGER NOT NULL DEFAULT 0,
    error         TEXT,
    meta_json     TEXT NOT NULL,
    tags_json     TEXT NOT NULL,
    cover_url     TEXT,
    updated_at    TEXT NOT NULL,
    PRIMARY KEY (job_id, position)
);
CREATE INDEX tracks_status ON tracks (job_id, status);
CREATE INDEX jobs_lookup ON jobs (target_kind, target_id, folder_key, state);
"""


class JobStore:
    """Хранилище заданий. Безопасно для вызовов из нескольких потоков."""

    def __init__(self, path: Path | None = None, max_path: int | None = None) -> None:
        self.path = path or default_db_path()
        self.max_path = max_path or default_max_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._migrate()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "JobStore":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # --- создание и поиск ------------------------------------------------------------

    def create_job(
        self, source: Source, folder: Path, quality: str, template: str | None = None
    ) -> Job:
        if quality not in QUALITIES:
            raise JobStoreError(f"Неизвестное качество: {quality!r}")
        template = template or source.info.template
        validate_template(template)
        folder = Path(os.path.abspath(folder))
        now = _now()
        info = source.info

        rows = []
        seen_tracks: set[str] = set()
        used_paths: set[str] = set()
        for position, track in enumerate(source.tracks):
            status, error = TrackStatus.PENDING, None
            rel = build_path(template, track.meta)
            if track.track_id in seen_tracks:
                status, error = TrackStatus.SKIPPED, DUPLICATE_REASON
            else:
                seen_tracks.add(track.track_id)
                if not track.available:
                    status, error = TrackStatus.SKIPPED, track.unavailable_reason
                fitted = self._fit_path(folder, rel, used_paths)
                if fitted is None:
                    if status is TrackStatus.PENDING:
                        status, error = TrackStatus.FAILED, PATH_TOO_LONG_ERROR
                else:
                    rel = fitted
                    used_paths.add(_path_key(rel))
            rows.append(
                (
                    position,
                    track.track_id,
                    track.album_id,
                    track.display_title,
                    track.display_artists,
                    rel.as_posix(),
                    status.value,
                    # Путь не спасти — повторять бесполезно, попытки сразу исчерпаны.
                    MAX_ATTEMPTS if error == PATH_TOO_LONG_ERROR else 0,
                    error,
                    _dump(asdict(track.meta)),
                    _dump(_tags_dict(track.tags)),
                    track.cover_url,
                    now,
                )
            )

        with self._tx() as conn:
            cur = conn.execute(
                """INSERT INTO jobs (target_kind, target_id, target_owner, title, subtitle,
                       cover_url, folder, folder_key, quality, template, state,
                       created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    info.target.kind.value,
                    info.target.id,
                    info.target.owner,
                    info.title,
                    info.subtitle,
                    info.cover_url,
                    str(folder),
                    _folder_key(folder),
                    quality,
                    template,
                    JobState.ACTIVE.value,
                    now,
                    now,
                ),
            )
            job_id = cur.lastrowid
            conn.executemany(
                """INSERT INTO tracks (job_id, position, track_id, album_id, title, artists,
                       rel_path, status, attempts, error, meta_json, tags_json, cover_url,
                       updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [(job_id, *row) for row in rows],
            )
        return self.job(job_id)

    def job(self, job_id: int) -> Job:
        with self._lock:
            row = self._conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                raise JobStoreError(f"Задание {job_id} не найдено")
            return self._job_from_row(row)

    def find_job(self, target: Target, folder: Path) -> Job | None:
        """Незавершённое задание с той же ссылкой и папкой — его предлагаем продолжить."""
        with self._lock:
            row = self._conn.execute(
                """SELECT * FROM jobs
                   WHERE target_kind = ? AND target_id = ? AND IFNULL(target_owner, '') = ?
                     AND folder_key = ? AND state = ?
                   ORDER BY id DESC LIMIT 1""",
                (
                    target.kind.value,
                    target.id,
                    target.owner or "",
                    _folder_key(Path(os.path.abspath(folder))),
                    JobState.ACTIVE.value,
                ),
            ).fetchone()
            return self._job_from_row(row) if row else None

    def unfinished_jobs(self) -> list[Job]:
        return self._jobs_where("state = ?", (JobState.ACTIVE.value,))

    def all_jobs(self) -> list[Job]:
        return self._jobs_where("1 = 1", ())

    def finished_jobs(self) -> list[Job]:
        """История: полностью скачанные задания, сначала новые."""
        return self._jobs_where("state = ?", (JobState.FINISHED.value,))

    def clear_finished(self) -> int:
        """Очистить историю. Незавершённые задания не трогает. Возвращает число удалённых."""
        with self._tx() as conn:
            cur = conn.execute("DELETE FROM jobs WHERE state = ?", (JobState.FINISHED.value,))
            return cur.rowcount

    def job_dir(self, job_id: int) -> PurePath:
        """Общая папка треков задания относительно его папки (альбом, плейлист).

        Для одного альбома — «Исполнитель/Альбом»; если треки разбросаны по разным
        альбомам — их общая часть пути (может быть пустой).
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT rel_path FROM tracks WHERE job_id = ?", (job_id,)
            ).fetchall()
        parents = [PurePath(r[0]).parent.as_posix() for r in rows]
        if not parents:
            return PurePath()
        common = os.path.commonpath(parents)
        return PurePath(common if common not in ("", ".") else "")

    def tracks(self, job_id: int) -> list[JobTrack]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM tracks WHERE job_id = ? ORDER BY position", (job_id,)
            ).fetchall()
            return [_track_from_row(r) for r in rows]

    # --- продолжение ---------------------------------------------------------------

    def tracks_to_download(self, job_id: int, max_attempts: int = MAX_ATTEMPTS) -> list[JobTrack]:
        """Что качать сейчас. «Скачан», но файла нет на диске, — снова «ждёт»."""
        job = self.job(job_id)
        for track in self.tracks(job_id):
            if track.status is TrackStatus.DONE and not (
                track.final_path and (job.folder / track.final_path).is_file()
            ):
                self._set_status(job_id, track.position, TrackStatus.PENDING, None, final=None)
        with self._lock:
            rows = self._conn.execute(
                """SELECT * FROM tracks
                   WHERE job_id = ? AND (status = ? OR (status = ? AND attempts < ?))
                   ORDER BY position""",
                (job_id, TrackStatus.PENDING.value, TrackStatus.FAILED.value, max_attempts),
            ).fetchall()
            return [_track_from_row(r) for r in rows]

    # --- отметки --------------------------------------------------------------------

    def mark_done(self, job_id: int, position: int, final_path: PurePath) -> None:
        """``final_path`` — относительно папки задания, с расширением."""
        self._set_status(job_id, position, TrackStatus.DONE, None, final=PurePath(final_path))

    def mark_skipped(self, job_id: int, position: int, reason: str) -> None:
        self._set_status(job_id, position, TrackStatus.SKIPPED, reason)

    def mark_failed(self, job_id: int, position: int, error: str) -> None:
        with self._tx() as conn:
            conn.execute(
                """UPDATE tracks SET status = ?, error = ?, attempts = attempts + 1,
                       updated_at = ?
                   WHERE job_id = ? AND position = ?""",
                (TrackStatus.FAILED.value, error, _now(), job_id, position),
            )
            self._touch(conn, job_id)

    def retry_failed(self, job_id: int) -> int:
        """Ручной повтор: треки с ошибкой снова «ждут». Возвращает их число."""
        with self._tx() as conn:
            cur = conn.execute(
                """UPDATE tracks SET status = ?, attempts = 0, error = NULL, updated_at = ?
                   WHERE job_id = ? AND status = ?""",
                (TrackStatus.PENDING.value, _now(), job_id, TrackStatus.FAILED.value),
            )
            self._touch(conn, job_id)
            return cur.rowcount

    def finish_job(self, job_id: int, state: JobState = JobState.FINISHED) -> None:
        with self._tx() as conn:
            conn.execute(
                "UPDATE jobs SET state = ?, updated_at = ? WHERE id = ?",
                (state.value, _now(), job_id),
            )

    def reopen_job(self, job_id: int) -> None:
        self.finish_job(job_id, JobState.ACTIVE)

    def delete_job(self, job_id: int) -> None:
        with self._tx() as conn:
            conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))

    # --- внутреннее -----------------------------------------------------------------

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def _migrate(self) -> None:
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise JobStoreError(
                f"База заданий создана более новой версией программы ({version}): {self.path}"
            )
        if version == 0:
            with self._tx() as conn:
                # executescript() сам делает COMMIT, поэтому выполняем по одной команде
                # внутри своей транзакции: схема создаётся целиком или не создаётся вовсе.
                for statement in filter(None, (s.strip() for s in _SCHEMA.split(";"))):
                    conn.execute(statement)
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _set_status(
        self,
        job_id: int,
        position: int,
        status: TrackStatus,
        error: str | None,
        final: PurePath | None = None,
    ) -> None:
        with self._tx() as conn:
            conn.execute(
                """UPDATE tracks SET status = ?, error = ?, final_path = ?, updated_at = ?
                   WHERE job_id = ? AND position = ?""",
                (
                    status.value,
                    error,
                    final.as_posix() if final else None,
                    _now(),
                    job_id,
                    position,
                ),
            )
            self._touch(conn, job_id)

    @staticmethod
    def _touch(conn: sqlite3.Connection, job_id: int) -> None:
        conn.execute("UPDATE jobs SET updated_at = ? WHERE id = ?", (_now(), job_id))

    def _jobs_where(self, where: str, params: tuple) -> list[Job]:
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM jobs WHERE {where} ORDER BY updated_at DESC, id DESC", params
            ).fetchall()
            return [self._job_from_row(r) for r in rows]

    def _job_from_row(self, row: sqlite3.Row) -> Job:
        counts = {status: 0 for status in TrackStatus}
        for status, count in self._conn.execute(
            "SELECT status, COUNT(*) FROM tracks WHERE job_id = ? GROUP BY status", (row["id"],)
        ):
            counts[TrackStatus(status)] = count
        return Job(
            id=row["id"],
            target=Target(TargetKind(row["target_kind"]), row["target_id"], row["target_owner"]),
            title=row["title"],
            subtitle=row["subtitle"],
            cover_url=row["cover_url"],
            folder=Path(row["folder"]),
            quality=row["quality"],
            template=row["template"],
            state=JobState(row["state"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            counts=counts,
        )

    def _fit_path(self, folder: Path, rel: PurePath, used: set[str]) -> PurePath | None:
        """Укорачивает имя файла под лимит длины пути и добавляет « (2)» при совпадении.

        ``None`` — не влезает даже с коротким именем (слишком длинные папки).
        """
        parent_len = _utf16_len(str(folder / rel.parent)) + 1  # +1 за разделитель
        room = self.max_path - parent_len - EXTENSION_RESERVE
        if room < MIN_FILE_NAME:
            return None
        name = rel.name
        candidate = rel.with_name(_shorten(name, room))
        number = 1
        while _path_key(candidate) in used:
            number += 1
            suffix = f" ({number})"
            candidate = rel.with_name(_shorten(name, room - len(suffix)) + suffix)
        return candidate


# --- сериализация -------------------------------------------------------------------


def _dump(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _tags_dict(tags: TrackTags) -> dict:
    data = asdict(tags)
    data.pop("cover", None)  # обложку в базе не храним, только ссылку
    return data


def _meta_from_json(text: str) -> TrackMeta:
    data = json.loads(text)
    for key in ("artists", "album_artists"):
        data[key] = tuple(data.get(key) or ())
    return TrackMeta(**data)


def _tags_from_json(text: str) -> TrackTags:
    data = json.loads(text)
    for key in ("artists", "album_artists"):
        data[key] = tuple(data.get(key) or ())
    return TrackTags(**data)


def _track_from_row(row: sqlite3.Row) -> JobTrack:
    return JobTrack(
        job_id=row["job_id"],
        position=row["position"],
        track_id=row["track_id"],
        album_id=row["album_id"],
        title=row["title"],
        artists=row["artists"],
        rel_path=PurePath(row["rel_path"]),
        final_path=Path(row["final_path"]) if row["final_path"] else None,
        status=TrackStatus(row["status"]),
        attempts=row["attempts"],
        error=row["error"],
        meta=_meta_from_json(row["meta_json"]),
        tags=_tags_from_json(row["tags_json"]),
        cover_url=row["cover_url"],
    )


# --- пути ---------------------------------------------------------------------------


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _folder_key(folder: Path) -> str:
    return os.path.normcase(os.path.normpath(str(folder)))


def _path_key(rel: PurePath) -> str:
    # В Windows регистр в именах не различается: «Intro» и «intro» — один файл.
    return rel.as_posix().casefold()


def _utf16_len(text: str) -> int:
    """Длина так, как её считает Windows (в единицах UTF-16)."""
    return len(text.encode("utf-16-le")) // 2


def _shorten(name: str, max_units: int) -> str:
    if _utf16_len(name) <= max_units:
        return name
    cut = name
    while cut and _utf16_len(cut) > max_units:
        cut = cut[:-1]
    return clean_component(cut)
