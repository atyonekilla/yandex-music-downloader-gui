"""Вкладки «Незавершённые» и «История» (шаг 4.5): настоящая база заданий во временной папке."""

import dataclasses
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fake_auth import FakeAuth
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QColor, QImage
from test_downloader import FakeDownload, flac_bytes, make_source, make_track
from test_gui_download import LINK, BlockingDownload, World, make_window, statuses, wait_idle

from yandex_music_downloader_ui.gui.download import DownloadController, Phase
from yandex_music_downloader_ui.gui.jobs_view import (
    FOLDER_MISSING,
    NOW_DOWNLOADING,
    ListMode,
    format_when,
    progress_text,
)
from yandex_music_downloader_ui.gui.main_window import (
    DOWNLOAD_INDEX,
    UNFINISHED_INDEX,
    MainWindow,
)
from yandex_music_downloader_ui.gui.preview import LinkPreview
from yandex_music_downloader_ui.gui.settings import Settings
from yandex_music_downloader_ui.gui.workers import TaskRunner
from yandex_music_downloader_ui.services.jobs import JobState, JobStore, TrackStatus

COVER = "https://avatars.yandex.net/get-music-content/1/abc/1000x1000"


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def setup_dialogs(w: MainWindow) -> None:
    w.confirm_answer = True
    w.confirmed: list[str] = []
    w._confirm = lambda text, info: (w.confirmed.append(text), w.confirm_answer)[1]
    w.opened: list[Path] = []
    w.open_folder = w.opened.append
    w.notes: list[str] = []
    w._notify = w.notes.append


def job_window(qtbot, world: World, workers: int = 1) -> MainWindow:
    w = make_window(qtbot, world, workers)
    setup_dialogs(w)
    return w


def paused_job(qtbot, w: MainWindow, world: World) -> None:
    """Загрузка, остановленная «Отменой» после первого трека."""
    blocking = BlockingDownload()
    world.client.files["1"] = [blocking]
    w.download_button.click()
    qtbot.waitUntil(blocking.started.is_set)
    w.cancel_button.click()
    blocking.release.set()
    wait_idle(qtbot, w)
    world.client.files["1"] = [FakeDownload("flac", [flac_bytes()])]


def tab_text(w: MainWindow, index: int) -> str:
    return w.tabs.tabText(index)


# --- подписи ------------------------------------------------------------------------------


def test_format_when() -> None:
    now = datetime(2026, 12, 1, 18, 0, tzinfo=UTC).astimezone()
    local = now.tzinfo

    def at(*args) -> str:
        return datetime(*args, tzinfo=local).isoformat()

    assert format_when(at(2026, 12, 1, 14, 5), now) == "сегодня, 14:05"
    assert format_when(at(2026, 11, 30, 21, 40), now) == "вчера, 21:40"
    assert format_when(at(2026, 3, 8, 9, 0), now) == "8 марта, 09:00"
    assert format_when(at(2025, 12, 1, 9, 0), now) == "1 декабря 2025, 09:00"
    assert format_when("не дата", now) == "не дата"


def test_progress_text(tmp_path: Path) -> None:
    source = make_source(*(make_track(str(i), f"Трек {i}") for i in (1, 2, 3, 4)))
    with JobStore(tmp_path / "j.sqlite") as store:
        job = store.create_job(source, tmp_path, "lossless")
        store.mark_done(job.id, 0, Path("a.flac"))
        store.mark_skipped(job.id, 1, "повтор")
        store.mark_failed(job.id, 2, "битый")
        job = store.job(job.id)
    assert progress_text(job, ListMode.UNFINISHED) == "2 из 4 · ошибок 1"
    assert progress_text(job, ListMode.HISTORY) == "2 из 4 · пропущено 1"


def test_job_dir_is_common_folder(tmp_path: Path) -> None:
    source = make_source(make_track("1", "Раз"), make_track("2", "Два"))
    with JobStore(tmp_path / "j.sqlite") as store:
        job = store.create_job(source, tmp_path, "lossless", "{album_artist}/{album}/{title}")
        rel = store.tracks(job.id)[0].rel_path.parent
        assert store.job_dir(job.id) == rel and str(rel) not in ("", ".")
        job2 = store.create_job(source, tmp_path, "lossless", "{title}")
        assert store.job_dir(job2.id) == Path()


# --- незавершённые ---------------------------------------------------------------------------


def test_empty_lists(qtbot, world: World) -> None:
    w = job_window(qtbot, world)
    assert tab_text(w, UNFINISHED_INDEX) == "Незавершённые"
    assert w.unfinished_list.rows == [] and not w.unfinished_list.message.isHidden()
    assert "Незавершённых заданий нет" in w.unfinished_list.message.text()
    assert "История пуста" in w.history_list.message.text()
    assert not w.history_list.clear_button.isEnabled()


def test_paused_job_listed_and_continued(qtbot, world: World) -> None:
    w = job_window(qtbot, world)
    paused_job(qtbot, w, world)
    assert tab_text(w, UNFINISHED_INDEX) == "Незавершённые (1)"
    (view,) = w.unfinished_list.views()
    assert view.title == "Мне нравится" and view.subtitle == "Плейлист"
    assert view.progress == "1 из 3" and "сегодня" in view.place and view.warning == ""

    w.tabs.setCurrentIndex(UNFINISHED_INDEX)
    w.unfinished_list.rows[0].primary_button.click()
    assert w.tabs.currentIndex() == DOWNLOAD_INDEX and w.download.busy
    wait_idle(qtbot, w)
    # первый трек скачан раньше: кодек из прошлой загрузки не хранится
    assert statuses(w) == ["Готово"] + ["Готово · FLAC"] * 2
    assert world.resolve_calls == 1  # список треков не запрашивали заново
    assert tab_text(w, UNFINISHED_INDEX) == "Незавершённые"
    assert w.unfinished_list.rows == []
    (view,) = w.history_list.views()
    assert view.progress == "3 из 3"


def test_continue_after_restart_fills_fields(qtbot, world: World, tmp_path: Path) -> None:
    """Программу закрыли посреди загрузки; при следующем запуске — «Продолжить»."""
    w = job_window(qtbot, world)
    paused_job(qtbot, w, world)
    w.close()

    fake = FakeAuth(token="good")
    fake.client = world.client
    runner = TaskRunner()
    preview = LinkPreview(runner, world.preview, lambda c, u: b"", delay_ms=10)
    download = DownloadController(runner, world.open_store, world.resolve)
    other = tmp_path / "Другая"
    w2 = MainWindow(
        Settings(folder=str(other), quality="nq"), tmp_path / "s2.json", fake.backend(), preview,
        download,
    )  # fmt: skip
    setup_dialogs(w2)
    qtbot.addWidget(w2)
    w2.show()
    qtbot.waitUntil(lambda: w2.session is not None)
    assert tab_text(w2, UNFINISHED_INDEX) == "Незавершённые (1)"

    w2.continue_job(w2.unfinished_list.rows[0].job)
    assert w2.link_edit.text() == LINK
    assert Path(w2.folder_edit.text()) == world.folder
    assert w2.quality_combo.currentData() == "lossless"
    wait_idle(qtbot, w2)
    assert statuses(w2) == ["Готово"] + ["Готово · FLAC"] * 2
    # Предпросмотр по подставленной ссылке пришёл позже — таблицу он не стёр.
    qtbot.waitUntil(lambda: w2.source_title.text() == "Мне нравится")
    assert w2.track_model.rowCount() == 3


def test_continue_needs_login(qtbot, world: World) -> None:
    w = job_window(qtbot, world)
    paused_job(qtbot, w, world)
    w.logout()
    w.tabs.setCurrentIndex(UNFINISHED_INDEX)
    w.unfinished_list.rows[0].primary_button.click()
    assert w.tabs.currentIndex() == DOWNLOAD_INDEX
    assert w.link_message.text() == "Чтобы продолжить, войдите"
    assert w.download.phase is Phase.IDLE


def test_delete_unfinished_keeps_files(qtbot, world: World) -> None:
    w = job_window(qtbot, world)
    paused_job(qtbot, w, world)
    done_file = w.track_model.row(0).path
    row = w.unfinished_list.rows[0]

    w.confirm_answer = False
    row.delete_button.click()
    assert w.confirmed == ["Удалить задание «Мне нравится»?"]
    assert len(w.unfinished_list.rows) == 1

    w.confirm_answer = True
    w.unfinished_list.rows[0].delete_button.click()
    assert w.unfinished_list.rows == [] and tab_text(w, UNFINISHED_INDEX) == "Незавершённые"
    assert done_file.is_file()  # файлы не трогаем
    with world.open_store() as store:
        assert store.all_jobs() == []
    # «Скачать» снова — без «Продолжить?», новое задание
    w.download_button.click()
    wait_idle(qtbot, w)
    assert w.asked == [] and world.resolve_calls == 2


def test_delete_hides_retry_for_deleted_job(qtbot, world: World) -> None:
    world.client.files["2"] = [ValueError("битый файл")]
    w = job_window(qtbot, world)
    w.download_button.click()
    wait_idle(qtbot, w)
    assert w.retry_button.isVisible()
    w.unfinished_list.rows[0].delete_button.click()
    assert not w.retry_button.isVisible() and w.download.job is None


def test_buttons_locked_while_downloading(qtbot, world: World) -> None:
    blocking = BlockingDownload()
    world.client.files["1"] = [blocking]
    w = job_window(qtbot, world)
    w.download_button.click()
    qtbot.waitUntil(blocking.started.is_set)
    w.tabs.setCurrentIndex(UNFINISHED_INDEX)  # свежий список при переключении
    (row,) = w.unfinished_list.rows
    assert row.view().warning == NOW_DOWNLOADING
    assert not row.primary_button.isEnabled() and not row.delete_button.isEnabled()
    w.delete_job(row.job)  # даже напрямую — не удаляет
    assert w.confirmed == []
    blocking.release.set()
    wait_idle(qtbot, w)
    assert w.unfinished_list.rows == []


def test_missing_folder_warning(qtbot, world: World, tmp_path: Path) -> None:
    gone = tmp_path / "Флешка"
    with world.open_store() as store:
        store.create_job(world.source(), gone, "lossless")
    w = job_window(qtbot, world)
    (view,) = w.unfinished_list.views()
    assert view.warning == FOLDER_MISSING
    assert view.progress == "0 из 3"


# --- история ---------------------------------------------------------------------------------


def test_history_open_folder(qtbot, world: World) -> None:
    w = job_window(qtbot, world)
    w.download_button.click()
    wait_idle(qtbot, w)
    (row,) = w.history_list.rows
    track_dir = w.track_model.row(0).path.parent
    assert str(track_dir) in row.view().place
    row.primary_button.click()
    assert w.opened == [track_dir]

    # Двойной щелчок по строке — то же самое.
    qtbot.mouseDClick(row, Qt.MouseButton.LeftButton)
    assert w.opened == [track_dir, track_dir]


def test_history_open_missing_folder(qtbot, world: World) -> None:
    import shutil

    w = job_window(qtbot, world)
    w.download_button.click()
    wait_idle(qtbot, w)
    shutil.rmtree(world.folder)
    w.history_list.rows[0].primary_button.click()
    assert w.opened == [] and w.notes and "Папка не найдена" in w.notes[0]


def test_clear_history_keeps_unfinished(qtbot, world: World, tmp_path: Path) -> None:
    w = job_window(qtbot, world)
    w.download_button.click()
    wait_idle(qtbot, w)
    with world.open_store() as store:
        store.create_job(world.source(), tmp_path / "Другая", "lossless")
    w.refresh_jobs()
    assert len(w.history_list.rows) == 1 and len(w.unfinished_list.rows) == 1

    w.confirm_answer = False
    w.history_list.clear_button.click()
    assert len(w.history_list.rows) == 1

    w.confirm_answer = True
    w.history_list.clear_button.click()
    assert w.confirmed[-1] == "Очистить историю?"
    assert w.history_list.rows == [] and not w.history_list.clear_button.isEnabled()
    assert len(w.unfinished_list.rows) == 1
    with world.open_store() as store:
        (job,) = store.all_jobs()
        assert job.state is JobState.ACTIVE


def test_delete_history_entry(qtbot, world: World) -> None:
    w = job_window(qtbot, world)
    w.download_button.click()
    wait_idle(qtbot, w)
    w.history_list.rows[0].delete_button.click()
    assert w.history_list.rows == []
    assert all(row.path.is_file() for row in w.track_model.rows())


# --- обложки ---------------------------------------------------------------------------------


def png_bytes() -> bytes:
    image = QImage(8, 8, QImage.Format.Format_RGB32)
    image.fill(QColor("#378ADD"))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data)


def test_covers_loaded_once(qtbot, world: World, tmp_path: Path) -> None:
    source = world.source()
    source = dataclasses.replace(source, info=dataclasses.replace(source.info, cover_url=COVER))
    with world.open_store() as store:
        store.create_job(source, tmp_path / "А", "lossless")
        store.create_job(source, tmp_path / "Б", "lossless")
    world.client.cover_result = png_bytes()
    w = job_window(qtbot, world)  # обложки запрашиваются сразу после входа
    fetched = world.client.cover_calls
    qtbot.waitUntil(lambda: all(not r.cover.pixmap().isNull() for r in w.unfinished_list.rows))
    assert fetched == [COVER.replace("1000x1000", "80x80")]
    w.refresh_jobs()  # из кэша, без новой загрузки
    assert all(not r.cover.pixmap().isNull() for r in w.unfinished_list.rows)
    assert len(fetched) == 1


def test_store_status_counts_match(qtbot, world: World) -> None:
    """Цифры в строке берутся из базы, а не из таблицы окна."""
    w = job_window(qtbot, world)
    paused_job(qtbot, w, world)
    with world.open_store() as store:
        (job,) = store.unfinished_jobs()
        assert job.counts[TrackStatus.DONE] == 1
    assert w.unfinished_list.rows[0].job.counts == job.counts
