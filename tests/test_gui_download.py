"""Загрузка из окна (шаг 4.4): настоящие загрузчик и база заданий, поддельный Яндекс.

Клиент и треки — из test_downloader, файлы пишутся во временную папку.
"""

import threading
from pathlib import Path

import pytest
from fake_auth import FakeAuth
from PySide6.QtCore import Qt
from test_downloader import FakeClient, FakeDownload, flac_bytes, make_source, make_track
from yandex_music.exceptions import UnauthorizedError

from yandex_music_downloader_ui.gui import main_window as main_window_module
from yandex_music_downloader_ui.gui.badger import BadgerState
from yandex_music_downloader_ui.gui.download import DownloadController, Phase
from yandex_music_downloader_ui.gui.main_window import CONTINUE, RESTART, MainWindow
from yandex_music_downloader_ui.gui.preview import LinkPreview
from yandex_music_downloader_ui.gui.settings import Settings
from yandex_music_downloader_ui.gui.track_model import RowState, codec_label, format_size
from yandex_music_downloader_ui.gui.workers import TaskRunner
from yandex_music_downloader_ui.services.jobs import JobState, JobStore, TrackStatus
from yandex_music_downloader_ui.services.resolver import SourceInfo

LINK = "https://music.yandex.ru/playlists/ab371522-e4ab-461a-9aca-ff2137b946bf"


class BlockingDownload(FakeDownload):
    """Файл «качается», пока тест не отпустит ``release``."""

    def __init__(self) -> None:
        super().__init__("flac", [flac_bytes()])
        self.started = threading.Event()
        self.release = threading.Event()

    def download_bytes(self) -> bytes:
        self.started.set()
        self.release.wait(5)
        return super().download_bytes()


class World:
    """Поддельный Яндекс: три трека «Мне нравится», все отдаются FLAC."""

    def __init__(self, tmp_path: Path) -> None:
        self.client = FakeClient()
        self.tracks = [make_track(str(i), f"Трек {i}") for i in (1, 2, 3)]
        for t in self.tracks:
            self.client.files[t.track_id] = [FakeDownload("flac", [flac_bytes()])]
        self.resolve_calls = 0
        self.db = tmp_path / "jobs.sqlite"
        self.folder = tmp_path / "Музыка"

    def source(self):
        return make_source(*self.tracks)

    def preview(self, client, target) -> SourceInfo:
        return self.source().info

    def resolve(self, client, target, on_progress):
        self.resolve_calls += 1
        on_progress(1, 3)
        on_progress(3, 3)
        return self.source()

    def open_store(self) -> JobStore:
        return JobStore(self.db)


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def make_window(qtbot, world: World, workers: int = 1) -> MainWindow:
    fake = FakeAuth(token="good")
    fake.client = world.client
    runner = TaskRunner()
    preview = LinkPreview(runner, world.preview, lambda c, u: b"", delay_ms=10)
    download = DownloadController(
        runner,
        store_factory=world.open_store,
        resolve_fn=world.resolve,
        downloader_options={"retry_delays": (0, 0, 0)},
    )
    settings = Settings(folder=str(world.folder), workers=workers)
    w = MainWindow(settings, world.db.with_name("s.json"), fake.backend(), preview, download)
    w.fake_auth = fake
    w.asked: list[str] = []
    w.answer = CONTINUE
    w._ask_continue = lambda job: (w.asked.append(job.title), w.answer)[1]
    w.revealed: list[Path] = []
    w.reveal_file = w.revealed.append
    qtbot.addWidget(w)
    w.show()
    qtbot.waitUntil(lambda: w.session is not None)
    w.link_edit.setText(LINK)
    qtbot.waitUntil(lambda: w.source_title.text() == "Мне нравится")
    return w


def statuses(w: MainWindow) -> list[str]:
    return [row.status for row in w.track_model.rows()]


def wait_idle(qtbot, w: MainWindow) -> None:
    qtbot.waitUntil(lambda: w.download.phase is Phase.IDLE, timeout=5000)


# --- полный цикл ------------------------------------------------------------------------


def test_full_download(qtbot, world: World) -> None:
    w = make_window(qtbot, world, workers=2)
    qtbot.mouseClick(w.download_button, Qt.MouseButton.LeftButton)
    assert not w.link_edit.isEnabled() and not w.download_button.isEnabled()
    assert not w.account_button.isEnabled() and w.cancel_button.isEnabled()
    wait_idle(qtbot, w)

    assert statuses(w) == ["Готово · FLAC"] * 3
    assert all(row.size and row.path.is_file() for row in w.track_model.rows())
    assert w.progress.state() is BadgerState.HAPPY and w.progress.value() == 1.0
    assert w.status_label.text() == "Готово: 3 из 3"
    assert not w.retry_button.isVisible() and not w.cancel_button.isEnabled()
    assert w.link_edit.isEnabled() and w.account_button.isEnabled()
    with world.open_store() as store:
        (job,) = store.all_jobs()
        assert job.state is JobState.FINISHED

    # Двойной щелчок по готовому треку показывает файл в Проводнике.
    w._track_double_clicked(w.track_model.index(1, 1))
    assert w.revealed == [w.track_model.row(1).path]

    # Таблица остаётся, пока не вставят другую ссылку.
    w.link_edit.setText(LINK + "?utm_source=web")
    qtbot.wait(50)
    assert w.track_model.rowCount() == 3
    w.link_edit.setText("https://music.yandex.ru/album/1")
    qtbot.waitUntil(lambda: w.track_model.rowCount() == 0)
    assert w.status_label.text() == "Нет загрузки"


def test_listing_progress_shown(qtbot, world: World) -> None:
    w = make_window(qtbot, world)
    seen: list[str] = []
    w.download.listing_progress.connect(lambda d, t: seen.append(w.status_label.text()))
    w.download_button.click()
    wait_idle(qtbot, w)
    assert seen[-1] == "Получаю список треков… 3 из 3"


# --- отмена и продолжение -------------------------------------------------------------


def test_cancel_then_continue(qtbot, world: World) -> None:
    blocking = BlockingDownload()
    world.client.files["1"] = [blocking]
    w = make_window(qtbot, world, workers=1)
    w.download_button.click()
    qtbot.waitUntil(blocking.started.is_set)
    qtbot.waitUntil(lambda: statuses(w)[0] == "Качается…")
    w.cancel_button.click()
    assert w.download.phase is Phase.STOPPING and "дожидаюсь" in w.status_label.text()
    blocking.release.set()  # начатый трек докачивается
    wait_idle(qtbot, w)

    assert statuses(w) == ["Готово · FLAC", "Ожидает", "Ожидает"]
    assert w.progress.state() is BadgerState.SIT
    assert w.status_label.text() == "Пауза: 1 из 3"

    w.download_button.click()  # та же ссылка и папка → «Продолжить?»
    assert w.asked == ["Мне нравится"]
    wait_idle(qtbot, w)
    assert statuses(w)[1:] == ["Готово · FLAC"] * 2
    assert w.progress.state() is BadgerState.HAPPY
    assert world.resolve_calls == 1  # продолжение не запрашивает список заново


def test_restart_replaces_job(qtbot, world: World) -> None:
    blocking = BlockingDownload()
    world.client.files["1"] = [blocking]
    w = make_window(qtbot, world)
    w.download_button.click()
    qtbot.waitUntil(blocking.started.is_set)
    w.cancel_button.click()
    blocking.release.set()
    wait_idle(qtbot, w)

    w.answer = RESTART
    w.download_button.click()
    wait_idle(qtbot, w)
    assert world.resolve_calls == 2
    with world.open_store() as store:
        jobs = store.all_jobs()
    assert len(jobs) == 1 and jobs[0].state is JobState.FINISHED
    # первый трек уже лежал на диске — в новом задании он пропущен, не скачан заново
    assert statuses(w)[0] == "Пропущен: уже был на диске"


def test_ask_cancel_does_nothing(qtbot, world: World) -> None:
    blocking = BlockingDownload()
    world.client.files["1"] = [blocking]
    w = make_window(qtbot, world)
    w.download_button.click()
    qtbot.waitUntil(blocking.started.is_set)
    w.cancel_button.click()
    blocking.release.set()
    wait_idle(qtbot, w)
    w.answer = None
    w.download_button.click()
    assert w.download.phase is Phase.IDLE and world.resolve_calls == 1


def test_cancel_while_listing_creates_no_job(qtbot, world: World) -> None:
    gate = threading.Event()
    original = world.resolve

    def slow_resolve(client, target, on_progress):
        gate.wait(5)
        return original(client, target, on_progress)

    world.resolve = slow_resolve
    w = make_window(qtbot, world)
    w.download.resolve_fn = slow_resolve
    w.download_button.click()
    assert w.download.phase is Phase.LISTING
    w.cancel_button.click()
    gate.set()
    wait_idle(qtbot, w)
    assert w.status_label.text() == "Нет загрузки"
    with world.open_store() as store:
        assert store.all_jobs() == []


# --- ошибки ---------------------------------------------------------------------------


def test_failed_track_then_retry(qtbot, world: World) -> None:
    world.client.files["2"] = [ValueError("битый файл")]
    w = make_window(qtbot, world)
    w.download_button.click()
    wait_idle(qtbot, w)

    assert statuses(w) == ["Готово · FLAC", "Ошибка: битый файл", "Готово · FLAC"]
    tooltip = w.track_model.data(w.track_model.index(1, 3), Qt.ItemDataRole.ToolTipRole)
    assert tooltip == "битый файл"
    assert w.track_model.row(1).state is RowState.FAILED
    assert w.progress.state() is BadgerState.SAD
    assert w.status_label.text() == "2 из 3 · ошибок 1"
    assert w.retry_button.isVisible()

    world.client.files["2"] = [FakeDownload("flac", [flac_bytes()])]
    w.retry_button.click()
    wait_idle(qtbot, w)
    assert statuses(w) == ["Готово · FLAC"] * 3
    assert w.progress.state() is BadgerState.HAPPY and not w.retry_button.isVisible()


def test_auth_lost_during_download(qtbot, world: World) -> None:
    for t in world.tracks:
        world.client.files[t.track_id] = [UnauthorizedError("401")]
    w = make_window(qtbot, world)
    w.download_button.click()
    wait_idle(qtbot, w)
    qtbot.waitUntil(lambda: w.account_button.text() == "Войти")
    assert w.session is None and w.fake_auth.store.load() is None
    assert "войдите" in w.status_label.text()
    with world.open_store() as store:
        (job,) = store.all_jobs()
        assert job.state is JobState.ACTIVE  # после входа задание можно продолжить
        assert job.counts[TrackStatus.FAILED] == 3


def test_listing_error_shown(qtbot, world: World) -> None:
    from yandex_music_downloader_ui.services.resolver import ResolveError

    def broken(client, target, on_progress):
        raise ResolveError("Плейлист не найден или скрыт владельцем")

    w = make_window(qtbot, world)
    w.download.resolve_fn = broken
    w.download_button.click()
    wait_idle(qtbot, w)
    assert w.status_label.text() == "Плейлист не найден или скрыт владельцем"
    assert w.download_button.isEnabled()


def test_download_needs_ready_preview(qtbot, world: World) -> None:
    w = make_window(qtbot, world)
    w.link_edit.setText("не ссылка")
    qtbot.waitUntil(w.link_message.isVisible)
    w.download_button.click()
    assert "дождитесь" in w.link_message.text() and w.download.phase is Phase.IDLE


def test_close_during_download_asks_and_stops(qtbot, world: World, monkeypatch) -> None:
    monkeypatch.setattr(main_window_module, "SHUTDOWN_WAIT_MS", 5000)
    blocking = BlockingDownload()
    world.client.files["1"] = [blocking]
    w = make_window(qtbot, world)
    asked: list[Phase] = []
    w._ask_quit = lambda phase: (asked.append(phase), True)[1]
    w.download_button.click()
    qtbot.waitUntil(blocking.started.is_set)
    threading.Timer(0.1, blocking.release.set).start()
    assert w.close()  # ждёт начатый трек, новые не начинает
    assert asked == [Phase.DOWNLOADING] and not w.isVisible()
    with JobStore(world.db) as store:
        (job,) = store.all_jobs()
        assert job.state is JobState.ACTIVE
        assert job.counts[TrackStatus.DONE] == 1 and job.counts[TrackStatus.PENDING] == 2


def test_close_during_download_can_be_declined(qtbot, world: World) -> None:
    blocking = BlockingDownload()
    world.client.files["1"] = [blocking]
    w = make_window(qtbot, world)
    w._ask_quit = lambda phase: False
    w.download_button.click()
    qtbot.waitUntil(blocking.started.is_set)
    assert not w.close()
    assert w.isVisible() and w.download.phase is Phase.DOWNLOADING
    blocking.release.set()
    qtbot.waitUntil(lambda: w.download.phase is Phase.IDLE, timeout=5000)


def test_close_without_download_does_not_ask(qtbot, world: World) -> None:
    w = make_window(qtbot, world)
    w._ask_quit = lambda phase: pytest.fail("не должно спрашивать")
    assert w.close()


# --- подписи --------------------------------------------------------------------------


def test_labels() -> None:
    assert codec_label("flac-mp4", 0) == "FLAC"
    assert codec_label("aac-mp4", 256) == "AAC 256"
    assert codec_label("mp3", 320) == "MP3 320"
    assert format_size(None) == ""
    assert format_size(500) == "1 КБ"
    assert format_size(850 * 1024) == "850 КБ"
    assert format_size(int(32.4 * 1024 * 1024)) == "32,4 МБ"
