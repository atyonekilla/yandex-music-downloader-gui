"""Фоновые задачи для окна: сеть и диск не должны подвешивать интерфейс.

``TaskRunner.start(fn, ...)`` выполняет ``fn(task)`` в отдельном потоке. Внутри
``fn`` можно вызывать ``task.report(value)`` — значение придёт в окно через
``on_progress`` — и смотреть ``task.cancel_event``. Результат или исключение
приходят в ``on_done``/``on_failed`` уже в потоке окна (сигналы Qt в очереди).
"""

import logging
import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

log = logging.getLogger(__name__)


class _Signals(QObject):
    progress = Signal(object)
    done = Signal(object)
    failed = Signal(object)


class Task:
    def __init__(self) -> None:
        self.cancel_event = threading.Event()
        self.signals = _Signals()
        self.finished = False

    def report(self, value: Any) -> None:
        self.signals.progress.emit(value)

    def cancel(self) -> None:
        self.cancel_event.set()

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()


class _Job(QRunnable):
    def __init__(self, fn: Callable[[Task], Any], task: Task) -> None:
        super().__init__()
        self.fn = fn
        self.task = task

    def run(self) -> None:
        try:
            result = self.fn(self.task)
        except Exception as exc:  # noqa: BLE001 — любую ошибку отдаём окну
            self.task.signals.failed.emit(exc)
        else:
            self.task.signals.done.emit(result)


class TaskRunner(QObject):
    def __init__(self, parent: QObject | None = None, max_threads: int = 4) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max_threads)
        self._tasks: set[Task] = set()

    def start(
        self,
        fn: Callable[[Task], Any],
        on_done: Callable[[Any], None] | None = None,
        on_failed: Callable[[Exception], None] | None = None,
        on_progress: Callable[[Any], None] | None = None,
    ) -> Task:
        task = Task()
        if on_progress is not None:
            task.signals.progress.connect(on_progress)
        task.signals.done.connect(lambda result: self._finish(task, on_done, result))
        task.signals.failed.connect(lambda exc: self._finish(task, on_failed, exc, failed=True))
        self._tasks.add(task)
        self._pool.start(_Job(fn, task))
        return task

    def _finish(self, task: Task, callback, value, failed: bool = False) -> None:
        task.finished = True
        self._tasks.discard(task)
        if callback is not None:
            callback(value)
        elif failed:
            log.error("Фоновая задача упала", exc_info=value)

    def active(self) -> int:
        return len(self._tasks)

    def shutdown(self, timeout_ms: int = 5000) -> bool:
        """Просит все задачи остановиться и ждёт их. True — все завершились."""
        for task in list(self._tasks):
            task.cancel()
        return self._pool.waitForDone(timeout_ms)
