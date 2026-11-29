"""Загрузчик: берёт треки из задания, качает, пишет теги и отмечает результат.

Один трек:
1. Файл ``<путь>.flac/.m4a/.mp3`` уже есть на диске → «пропущен: уже был на диске».
2. ``tracks_file_info`` с качеством задания → формат по фактическому кодеку.
3. ``download_bytes`` (с расшифровкой) → сверка байтов с форматом.
4. Обложка — один раз на адрес, с кэшем на всё задание.
5. Временный файл ``.ymd-<id>.part`` → теги → переименование в итоговое имя.
6. ``mark_done``.

Решения:
* сетевые ошибки: до 3 быстрых повторов с паузами 2 → 5 → 10 с; не помогло —
  ошибка трека (расходует одну из трёх попыток задания);
* «нет авторизации» (401/403) на одном треке — ошибка трека; три подряд —
  токен недействителен, задание останавливается;
* «Отмена» — новые треки не начинаем, уже качающиеся (до числа потоков) дожидаемся;
* задание с ошибками остаётся незавершённым, чтобы их можно было повторить.

События отправляются из рабочих потоков; колбэк должен быть потокобезопасным
(в GUI он передаёт событие в главный поток через сигнал Qt).
"""

import os
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePath
from typing import TypeVar

from yandex_music import Client
from yandex_music.exceptions import (
    BadRequestError,
    NetworkError,
    NotFoundError,
    UnauthorizedError,
)

from ..core.formats import REQUESTED_CODECS, check_data, format_for_codec
from ..core.tagging import Cover, write_tags
from .jobs import MAX_ATTEMPTS, JobState, JobStore, JobTrack, TrackStatus

DEFAULT_WORKERS = 2
MAX_WORKERS = 4
RETRY_DELAYS: tuple[float, ...] = (2, 5, 10)
AUTH_FAILURES_TO_STOP = 3
AUDIO_EXTENSIONS = (".flac", ".m4a", ".mp3")
PART_PREFIX = ".ymd-"
PART_SUFFIX = ".part"

T = TypeVar("T")

ALREADY_ON_DISK = "Уже был на диске"
AUTH_STOPPED = "Токен недействителен: войдите заново и продолжите задание"


# --- события ------------------------------------------------------------------------


@dataclass(frozen=True)
class JobStarted:
    job_id: int
    total: int
    to_download: int
    counts: dict[TrackStatus, int]


@dataclass(frozen=True)
class TrackStarted:
    job_id: int
    position: int
    title: str
    artists: str


@dataclass(frozen=True)
class TrackDone:
    job_id: int
    position: int
    path: PurePath  # относительно папки задания
    codec: str
    bitrate: int
    size: int


@dataclass(frozen=True)
class TrackSkipped:
    job_id: int
    position: int
    reason: str


@dataclass(frozen=True)
class TrackFailed:
    job_id: int
    position: int
    error: str
    attempts_left: int


@dataclass(frozen=True)
class Warning:  # noqa: A001 — имя события, не встроенное предупреждение
    job_id: int
    position: int | None
    message: str


@dataclass(frozen=True)
class JobFinished:
    job_id: int
    counts: dict[TrackStatus, int]
    cancelled: bool
    finished: bool  # всё скачано или пропущено, ошибок нет
    error: str | None = None


Event = JobStarted | TrackStarted | TrackDone | TrackSkipped | TrackFailed | Warning | JobFinished
EventCallback = Callable[[Event], None]


class _Cancelled(Exception):
    """Отмена во время ожидания перед повтором: трек остаётся «ждёт»."""


@dataclass
class _State:
    lock: threading.Lock = field(default_factory=threading.Lock)
    auth_failures_in_row: int = 0
    auth_stopped: bool = False


# --- загрузчик ----------------------------------------------------------------------


class Downloader:
    def __init__(
        self,
        client: Client,
        store: JobStore,
        job_id: int,
        *,
        workers: int = DEFAULT_WORKERS,
        on_event: EventCallback | None = None,
        cancel: threading.Event | None = None,
        retry_delays: Sequence[float] = RETRY_DELAYS,
    ) -> None:
        if not 1 <= workers <= MAX_WORKERS:
            raise ValueError(f"Потоков должно быть от 1 до {MAX_WORKERS}")
        self.client = client
        self.store = store
        self.job_id = job_id
        self.workers = workers
        self.cancel = cancel or threading.Event()
        self.retry_delays = tuple(retry_delays)
        self._on_event = on_event
        self._state = _State()
        self._covers: dict[str, Cover | None] = {}
        self._covers_lock = threading.Lock()
        self._job = store.job(job_id)

    def run(self) -> JobFinished:
        """Качает всё, что осталось. Блокирует до конца или до отмены."""
        job = self._job
        todo = self.store.tracks_to_download(self.job_id)
        self._remove_part_files(todo)
        self._emit(
            JobStarted(self.job_id, job.total, len(todo), self.store.job(self.job_id).counts)
        )

        with ThreadPoolExecutor(max_workers=self.workers, thread_name_prefix="ymd") as pool:
            for future in [pool.submit(self._process, track) for track in todo]:
                future.result()

        counts = self.store.job(self.job_id).counts
        finished = counts[TrackStatus.PENDING] == 0 and counts[TrackStatus.FAILED] == 0
        if finished:
            self.store.finish_job(self.job_id, JobState.FINISHED)
        result = JobFinished(
            job_id=self.job_id,
            counts=counts,
            cancelled=self.cancel.is_set() and not self._state.auth_stopped,
            finished=finished,
            error=AUTH_STOPPED if self._state.auth_stopped else None,
        )
        self._emit(result)
        return result

    # --- один трек ------------------------------------------------------------------

    def _process(self, track: JobTrack) -> None:
        if self.cancel.is_set():
            return
        self._emit(TrackStarted(self.job_id, track.position, track.title, track.artists))
        base = self._job.folder / track.rel_path

        if _existing_file(base) is not None:
            self.store.mark_skipped(self.job_id, track.position, ALREADY_ON_DISK)
            self._emit(TrackSkipped(self.job_id, track.position, ALREADY_ON_DISK))
            return

        part = base.parent / f"{PART_PREFIX}{track.track_id}{PART_SUFFIX}"
        try:
            info = self._with_retries(
                lambda: self.client.tracks_file_info(
                    track.track_id,
                    quality=self._job.quality,
                    codecs=list(REQUESTED_CODECS),
                    transport="encraw",
                )
            )
            download = info.download_info if info else None
            if download is None:
                raise ValueError("Сервер не вернул информацию о файле")
            audio_format = format_for_codec(download.codec)
            data = self._with_retries(download.download_bytes)
            check_data(data, audio_format)
            cover = self._cover(track)

            final = base.with_name(base.name + audio_format.extension)
            final.parent.mkdir(parents=True, exist_ok=True)
            part.write_bytes(data)
            write_tags(part, audio_format.container, replace(track.tags, cover=cover))
            os.replace(part, final)
        except _Cancelled:
            _unlink(part)
            return
        except UnauthorizedError as exc:
            _unlink(part)
            self._fail(track, f"Нет доступа: {exc or 'сервер отказал'}", auth=True)
            return
        except Exception as exc:  # noqa: BLE001 — ошибка одного трека не должна ронять задание
            _unlink(part)
            self._fail(track, _describe(exc))
            return

        with self._state.lock:
            self._state.auth_failures_in_row = 0
        rel = final.relative_to(self._job.folder)
        self.store.mark_done(self.job_id, track.position, rel)
        self._emit(
            TrackDone(
                self.job_id,
                track.position,
                PurePath(rel),
                download.codec,
                download.bitrate or 0,
                len(data),
            )
        )

    def _fail(self, track: JobTrack, error: str, auth: bool = False) -> None:
        self.store.mark_failed(self.job_id, track.position, error)
        left = max(0, MAX_ATTEMPTS - (track.attempts + 1))
        self._emit(TrackFailed(self.job_id, track.position, error, left))
        with self._state.lock:
            if not auth:
                self._state.auth_failures_in_row = 0
                return
            self._state.auth_failures_in_row += 1
            if self._state.auth_failures_in_row >= AUTH_FAILURES_TO_STOP:
                self._state.auth_stopped = True
                self.cancel.set()

    # --- повторы и обложки ----------------------------------------------------------

    def _with_retries(self, call: Callable[[], T]) -> T:
        for delay in (*self.retry_delays, None):
            try:
                return call()
            except (UnauthorizedError, BadRequestError, NotFoundError):
                raise  # повтор не поможет
            except NetworkError:
                if delay is None:
                    raise
                # Ждём, но просыпаемся сразу, если нажали «Отмена».
                if self.cancel.wait(delay):
                    raise _Cancelled() from None
        raise AssertionError("недостижимо")

    def _cover(self, track: JobTrack) -> Cover | None:
        url = track.cover_url
        if not url:
            return None
        # Один замок на все обложки: они маленькие, зато каждая качается ровно один раз.
        with self._covers_lock:
            if url in self._covers:
                return self._covers[url]
            cover = None
            try:
                cover = Cover.from_bytes(
                    self._with_retries(lambda: self.client.request.retrieve(url))
                )
            except _Cancelled:
                raise
            except Exception as exc:  # noqa: BLE001 — без обложки трек всё равно сохраняем
                self._emit(
                    Warning(self.job_id, track.position, f"Обложка не скачалась: {_describe(exc)}")
                )
            self._covers[url] = cover
            return cover

    # --- служебное ------------------------------------------------------------------

    def _remove_part_files(self, todo: Sequence[JobTrack]) -> None:
        """Удаляет свои недописанные файлы от прошлого обрыва (только по своему шаблону)."""
        for track in todo:
            part = (self._job.folder / track.rel_path).parent / (
                f"{PART_PREFIX}{track.track_id}{PART_SUFFIX}"
            )
            _unlink(part)

    def _emit(self, event: Event) -> None:
        if self._on_event is None:
            return
        try:
            self._on_event(event)
        except Exception:  # noqa: BLE001, S110 — ошибка в окне не должна ломать загрузку
            pass


def _existing_file(base: Path) -> Path | None:
    for extension in AUDIO_EXTENSIONS:
        candidate = base.with_name(base.name + extension)
        if candidate.is_file():
            return candidate
    return None


def _unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _describe(exc: BaseException) -> str:
    text = str(exc).strip()
    if isinstance(exc, NetworkError):
        return f"Ошибка сети: {text or type(exc).__name__}"
    return text or type(exc).__name__
