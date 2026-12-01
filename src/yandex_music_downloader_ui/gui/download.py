"""Загрузка из окна: список треков → задание → загрузчик, всё в фоне.

Сам загрузчик и база заданий — из ``services`` (шаги 3.5–3.6). Здесь только
порядок шагов и перевод событий загрузчика в сигналы Qt (в потоке окна).

Задание с той же ссылкой и папкой ищется до начала: окно спрашивает
«Продолжить?» и вызывает ``resume`` или ``start_new(replace_job_id=…)``.
Старое задание удаляется, только когда новый список треков уже получен.
"""

from collections.abc import Callable
from enum import StrEnum
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

from ..core.links import Target
from ..core.paths import DEFAULT_PLAYLIST_TEMPLATE
from ..services.client import AuthError
from ..services.downloader import AUTH_STOPPED, Downloader, JobFinished
from ..services.jobs import Job, JobStore, JobStoreError
from ..services.resolver import ResolveError, ResolveNetworkError, Source, resolve
from .preview import NO_NETWORK
from .workers import Task, TaskRunner


class Phase(StrEnum):
    IDLE = "idle"
    LISTING = "listing"  # получаем список треков
    DOWNLOADING = "downloading"
    STOPPING = "stopping"  # нажали «Отмена», ждём начатые треки


class DownloadController(QObject):
    phase_changed = Signal(str)
    listing_progress = Signal(int, object)  # (готово, всего или None)
    job_loaded = Signal(object, object)  # (Job, list[JobTrack])
    event = Signal(object)  # события загрузчика
    finished = Signal(object)  # JobFinished или None, если до загрузки не дошло
    failed = Signal(str)  # понятный текст ошибки
    auth_expired = Signal()

    def __init__(
        self,
        runner: TaskRunner,
        store_factory: Callable[[], JobStore] = JobStore,
        resolve_fn: Callable[..., Source] = resolve,
        downloader_cls: type[Downloader] = Downloader,
        downloader_options: dict[str, Any] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.runner = runner
        self.store_factory = store_factory
        self.resolve_fn = resolve_fn
        self.downloader_cls = downloader_cls
        self.downloader_options = downloader_options or {}
        self.phase = Phase.IDLE
        self.job: Job | None = None
        self._store: JobStore | None = None
        self._task: Task | None = None

    @property
    def store(self) -> JobStore:
        """База открывается при первой загрузке, а не при запуске окна."""
        if self._store is None:
            self._store = self.store_factory()
        return self._store

    @property
    def busy(self) -> bool:
        return self.phase is not Phase.IDLE

    # --- команды окна ---------------------------------------------------------------

    def find_existing(self, target: Target, folder: Path) -> Job | None:
        return self.store.find_job(target, folder)

    # --- списки заданий (вкладки «Незавершённые» и «История») ------------------------

    def unfinished_jobs(self) -> list[Job]:
        return self.store.unfinished_jobs()

    def finished_jobs(self) -> list[Job]:
        return self.store.finished_jobs()

    def job_folder(self, job: Job) -> Path:
        """Папка, где лежат треки задания: «…\\Исполнитель\\Альбом»."""
        return job.folder / self.store.job_dir(job.id)

    def delete_job(self, job_id: int) -> None:
        """Только запись о задании; файлы остаются. Качающееся задание не удаляем."""
        if self.busy and self.job is not None and self.job.id == job_id:
            return
        self.store.delete_job(job_id)
        if self.job is not None and self.job.id == job_id:
            self.job = None  # «Повторить ошибки» для удалённого задания уже не сработает

    def clear_history(self) -> int:
        count = self.store.clear_finished()
        if self.job is not None and not self.busy:
            try:
                self.store.job(self.job.id)
            except JobStoreError:
                self.job = None
        return count

    def start_new(
        self,
        client: Any,
        target: Target,
        folder: Path,
        quality: str,
        templates: tuple[str, str],
        workers: int,
        replace_job_id: int | None = None,
    ) -> None:
        """Новое задание. ``templates`` — (для альбомов, для плейлистов)."""
        store = self.store

        def work(task: Task) -> Job | None:
            source = self.resolve_fn(client, target, lambda done, total: task.report((done, total)))
            if task.cancelled:
                return None  # «Отмена», пока получали список: задание не создаём
            album, playlist = templates
            template = playlist if source.info.template == DEFAULT_PLAYLIST_TEMPLATE else album
            if replace_job_id is not None:
                store.delete_job(replace_job_id)
            return store.create_job(source, folder, quality, template)

        self._set_phase(Phase.LISTING)
        self._task = self.runner.start(
            work,
            on_done=lambda job: self._job_created(client, job, workers),
            on_failed=self._listing_failed,
            on_progress=lambda value: self.listing_progress.emit(*value),
        )

    def resume(self, client: Any, job: Job, workers: int) -> None:
        self._load_and_run(client, self.store.job(job.id), workers)

    def retry_failed(self, client: Any, workers: int) -> int:
        if self.job is None or self.busy:
            return 0
        count = self.store.retry_failed(self.job.id)
        self.store.reopen_job(self.job.id)
        self._run(client, self.store.job(self.job.id), workers)
        return count

    def cancel(self) -> None:
        if self._task is not None and self.busy:
            self._task.cancel()
            self._set_phase(Phase.STOPPING)

    def shutdown(self, timeout_ms: int) -> None:
        """Закрытие окна: просим остановиться, ждём начатые треки, закрываем базу."""
        self.cancel()
        self.runner.shutdown(timeout_ms)
        self.close()

    def close(self) -> None:
        if self._store is not None:
            self._store.close()
            self._store = None

    # --- шаги -----------------------------------------------------------------------

    def _job_created(self, client: Any, job: Job | None, workers: int) -> None:
        if job is None:
            self._set_phase(Phase.IDLE)
            self.finished.emit(None)
            return
        self._load_and_run(client, job, workers)

    def _load_and_run(self, client: Any, job: Job, workers: int) -> None:
        self.job = job
        self.job_loaded.emit(job, self.store.tracks(job.id))
        self._run(client, job, workers)

    def _run(self, client: Any, job: Job, workers: int) -> None:
        self.job = job
        store = self.store

        def work(task: Task) -> JobFinished:
            downloader = self.downloader_cls(
                client,
                store,
                job.id,
                workers=workers,
                on_event=task.report,
                cancel=task.cancel_event,
                **self.downloader_options,
            )
            return downloader.run()

        self._set_phase(Phase.DOWNLOADING)
        self._task = self.runner.start(
            work,
            on_done=self._download_done,
            on_failed=self._download_failed,
            on_progress=self.event.emit,
        )

    def _download_done(self, result: JobFinished) -> None:
        self._task = None
        self.job = self.store.job(result.job_id)
        self._set_phase(Phase.IDLE)
        self.finished.emit(result)
        if result.error == AUTH_STOPPED:
            self.auth_expired.emit()

    def _download_failed(self, exc: Exception) -> None:
        self._task = None
        self._set_phase(Phase.IDLE)
        self.failed.emit(f"Загрузка прервалась: {exc}")
        self.finished.emit(None)

    def _listing_failed(self, exc: Exception) -> None:
        self._task = None
        self._set_phase(Phase.IDLE)
        if isinstance(exc, AuthError):
            self.failed.emit("Вход устарел — войдите снова")
            self.auth_expired.emit()
        elif isinstance(exc, ResolveNetworkError):
            self.failed.emit(NO_NETWORK)
        elif isinstance(exc, ResolveError | JobStoreError):
            self.failed.emit(str(exc))
        else:
            self.failed.emit(f"Не получилось получить список треков: {exc}")
        self.finished.emit(None)

    def _set_phase(self, phase: Phase) -> None:
        self.phase = phase
        self.phase_changed.emit(phase.value)
