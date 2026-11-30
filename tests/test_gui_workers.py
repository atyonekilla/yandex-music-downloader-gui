"""Фоновые задачи: результат, ошибка, ход работы и отмена приходят в поток окна."""

import threading

from PySide6.QtCore import QThread

from yandex_music_downloader_ui.gui.workers import TaskRunner


def test_result_and_progress_arrive_in_gui_thread(qtbot) -> None:
    runner = TaskRunner()
    gui_thread = QThread.currentThread()
    seen: dict = {"progress": [], "threads": set()}

    def work(task):
        seen["worker"] = threading.get_ident()
        task.report(1)
        task.report(2)
        return "готово"

    def on_progress(value):
        seen["progress"].append(value)
        seen["threads"].add(QThread.currentThread() is gui_thread)

    def on_done(result):
        seen["result"] = result
        seen["threads"].add(QThread.currentThread() is gui_thread)

    runner.start(work, on_done=on_done, on_progress=on_progress)
    qtbot.waitUntil(lambda: "result" in seen)
    assert seen["result"] == "готово" and seen["progress"] == [1, 2]
    assert seen["threads"] == {True}
    assert seen["worker"] != threading.get_ident()
    assert runner.active() == 0


def test_error_goes_to_on_failed(qtbot) -> None:
    runner = TaskRunner()
    errors: list[Exception] = []

    def work(task):
        raise ValueError("сломалось")

    runner.start(work, on_failed=errors.append)
    qtbot.waitUntil(lambda: bool(errors))
    assert isinstance(errors[0], ValueError)


def test_shutdown_cancels_and_waits(qtbot) -> None:
    runner = TaskRunner()
    started = threading.Event()

    def work(task):
        started.set()
        task.cancel_event.wait(10)
        return task.cancelled

    task = runner.start(work)
    started.wait(2)
    assert runner.active() == 1
    assert runner.shutdown(3000)
    assert task.cancelled
