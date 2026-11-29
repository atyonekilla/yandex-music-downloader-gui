"""Тесты загрузчика: поддельный клиент, настоящие JobStore, теги и файлы во временной папке."""

import struct
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from mutagen.flac import FLAC
from mutagen.id3 import ID3
from yandex_music.exceptions import NetworkError, TimedOutError, UnauthorizedError

from yandex_music_downloader_ui.core.links import Target, TargetKind
from yandex_music_downloader_ui.core.paths import DEFAULT_PLAYLIST_TEMPLATE, TrackMeta
from yandex_music_downloader_ui.core.tagging import TrackTags
from yandex_music_downloader_ui.services.downloader import (
    ALREADY_ON_DISK,
    AUTH_STOPPED,
    Downloader,
    JobFinished,
    JobStarted,
    TrackDone,
    TrackFailed,
    TrackSkipped,
    TrackStarted,
    Warning,
)
from yandex_music_downloader_ui.services.jobs import JobState, JobStore, TrackStatus
from yandex_music_downloader_ui.services.resolver import ResolvedTrack, Source, SourceInfo

COVER_URL = "https://avatars.example/cover/1000x1000"
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64


def flac_bytes() -> bytes:
    packed = (44100 << 44) | (1 << 41) | (15 << 36)
    body = struct.pack(">HH", 4096, 4096) + b"\0" * 6 + packed.to_bytes(8, "big") + b"\0" * 16
    return b"fLaC" + bytes([0x80]) + len(body).to_bytes(3, "big") + body


def mp3_bytes() -> bytes:
    return (b"\xff\xfb\x90\x00" + b"\0" * 413) * 20


class FakeDownload:
    def __init__(self, codec: str, outcomes: list) -> None:
        self.codec = codec
        self.bitrate = 0 if codec.startswith("flac") else 320
        self._outcomes = outcomes

    def download_bytes(self) -> bytes:
        outcome = self._outcomes.pop(0) if len(self._outcomes) > 1 else self._outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class FakeClient:
    """``files[track_id]`` — список исходов tracks_file_info: FakeDownload, None или исключение."""

    def __init__(self) -> None:
        self.files: dict[str, list] = {}
        self.file_info_calls: list[tuple[str, str]] = []
        self.cover_calls: list[str] = []
        self.cover_result: object = JPEG
        self.lock = threading.Lock()
        self.request = SimpleNamespace(retrieve=self._retrieve)

    def tracks_file_info(self, track_id, quality, codecs, transport):
        with self.lock:
            self.file_info_calls.append((track_id, quality))
            outcomes = self.files[track_id]
            outcome = outcomes.pop(0) if len(outcomes) > 1 else outcomes[0]
        assert transport == "encraw" and "aac" not in codecs
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(download_info=outcome) if outcome is not None else None

    def _retrieve(self, url):
        with self.lock:
            self.cover_calls.append(url)
        if isinstance(self.cover_result, Exception):
            raise self.cover_result
        return self.cover_result


def make_track(track_id: str, title: str, cover_url: str | None = COVER_URL) -> ResolvedTrack:
    meta = TrackMeta(title=title, artists=("Бюро",), playlist="Мне нравится", track_id=track_id)
    tags = TrackTags(title=title, artists=("Бюро",), album="Альбом")
    return ResolvedTrack(track_id, "1", True, None, meta, tags, cover_url)


def make_source(*tracks: ResolvedTrack) -> Source:
    target = Target(TargetKind.PLAYLIST, "ab371522-e4ab-461a-9aca-ff2137b946bf")
    info = SourceInfo(target, "Мне нравится", None, None, len(tracks), DEFAULT_PLAYLIST_TEMPLATE)
    return Source(info, tracks)


@pytest.fixture
def store(tmp_path: Path):
    with JobStore(tmp_path / "jobs.sqlite") as s:
        yield s


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    return tmp_path / "Музыка"


def run(client, store, job_id, **kwargs):
    events: list = []
    lock = threading.Lock()

    def on_event(event) -> None:
        with lock:
            events.append(event)

    kwargs.setdefault("retry_delays", (0, 0, 0))
    result = Downloader(client, store, job_id, on_event=on_event, **kwargs).run()
    return result, events


# --- успешная загрузка ------------------------------------------------------------


def test_downloads_flac_and_mp3_with_tags(store: JobStore, folder: Path) -> None:
    client = FakeClient()
    client.files["1"] = [FakeDownload("flac", [flac_bytes()])]
    client.files["2"] = [FakeDownload("mp3", [mp3_bytes()])]
    job = store.create_job(
        make_source(make_track("1", "Всё ещё люди"), make_track("2", "Джаз")), folder, "lossless"
    )

    result, events = run(client, store, job.id, workers=1)

    flac_path = folder / "Мне нравится" / "Бюро - Всё ещё люди.flac"
    mp3_path = folder / "Мне нравится" / "Бюро - Джаз.mp3"
    assert flac_path.is_file() and mp3_path.is_file()
    audio = FLAC(flac_path)
    assert audio["TITLE"] == ["Всё ещё люди"] and audio["ALBUM"] == ["Альбом"]
    assert audio.pictures[0].data == JPEG
    assert ID3(mp3_path)["TIT2"].text == ["Джаз"]
    assert not list(folder.rglob("*.part"))

    assert result.finished and not result.cancelled and result.error is None
    assert store.job(job.id).state is JobState.FINISHED
    assert [t.status for t in store.tracks(job.id)] == [TrackStatus.DONE, TrackStatus.DONE]
    assert store.tracks(job.id)[0].final_path == Path("Мне нравится", "Бюро - Всё ещё люди.flac")
    assert client.file_info_calls == [("1", "lossless"), ("2", "lossless")]

    kinds = [type(e) for e in events]
    assert kinds == [JobStarted, TrackStarted, TrackDone, TrackStarted, TrackDone, JobFinished]
    done = [e for e in events if isinstance(e, TrackDone)]
    assert done[0].codec == "flac" and done[1].bitrate == 320 and done[0].size > 0


def test_existing_file_is_skipped(store: JobStore, folder: Path) -> None:
    client = FakeClient()
    job = store.create_job(make_source(make_track("1", "a")), folder, "nq")
    existing = folder / "Мне нравится" / "Бюро - a.m4a"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"old")

    result, events = run(client, store, job.id)
    assert client.file_info_calls == []
    assert existing.read_bytes() == b"old"
    assert store.tracks(job.id)[0].status is TrackStatus.SKIPPED
    assert any(isinstance(e, TrackSkipped) and e.reason == ALREADY_ON_DISK for e in events)
    assert result.finished


# --- ошибки трека -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("outcome", "message"),
    [
        (FakeDownload("aac", [b"x"]), "Неподдерживаемый кодек"),
        (FakeDownload("flac", [b"\x8a\x13encrypted"]), "расшифровка"),
        (FakeDownload("mp3", [flac_bytes()]), "похож на flac"),
        (None, "не вернул информацию"),
    ],
)
def test_track_errors(store: JobStore, folder: Path, outcome, message: str) -> None:
    client = FakeClient()
    client.files["1"] = [outcome]
    job = store.create_job(make_source(make_track("1", "a")), folder, "nq")

    result, events = run(client, store, job.id)
    track = store.tracks(job.id)[0]
    assert track.status is TrackStatus.FAILED and message in track.error and track.attempts == 1
    # На диске не осталось ни итогового, ни временного файла.
    assert not folder.exists() or not [p for p in folder.rglob("*") if p.is_file()]
    failed = [e for e in events if isinstance(e, TrackFailed)]
    assert failed[0].attempts_left == 2
    assert not result.finished
    assert store.job(job.id).state is JobState.ACTIVE  # задание с ошибками не завершается


def test_network_error_is_retried(store: JobStore, folder: Path) -> None:
    client = FakeClient()
    client.files["1"] = [TimedOutError(), NetworkError("503"), FakeDownload("flac", [flac_bytes()])]
    job = store.create_job(make_source(make_track("1", "a")), folder, "nq")
    result, _ = run(client, store, job.id)
    assert store.tracks(job.id)[0].status is TrackStatus.DONE
    assert len(client.file_info_calls) == 3 and result.finished


def test_download_retried_inside_one_attempt(store: JobStore, folder: Path) -> None:
    client = FakeClient()
    client.files["1"] = [FakeDownload("flac", [NetworkError("reset"), flac_bytes()])]
    job = store.create_job(make_source(make_track("1", "a")), folder, "nq")
    run(client, store, job.id)
    assert store.tracks(job.id)[0].status is TrackStatus.DONE


def test_retries_exhausted(store: JobStore, folder: Path) -> None:
    client = FakeClient()
    client.files["1"] = [NetworkError("down")]
    job = store.create_job(make_source(make_track("1", "a")), folder, "nq")
    run(client, store, job.id)
    track = store.tracks(job.id)[0]
    assert track.status is TrackStatus.FAILED and "Ошибка сети" in track.error
    assert len(client.file_info_calls) == 4  # первая попытка + 3 повтора


# --- отмена и продолжение ---------------------------------------------------------


def test_cancel_then_resume(store: JobStore, folder: Path) -> None:
    client = FakeClient()
    for i in "123":
        client.files[i] = [FakeDownload("flac", [flac_bytes()])]
    job = store.create_job(make_source(*(make_track(i, f"T{i}") for i in "123")), folder, "nq")
    cancel = threading.Event()

    def on_event(event) -> None:
        if isinstance(event, TrackDone):
            cancel.set()

    result = Downloader(client, store, job.id, workers=1, cancel=cancel, on_event=on_event).run()
    assert result.cancelled and not result.finished
    assert [t.status for t in store.tracks(job.id)] == [
        TrackStatus.DONE,
        TrackStatus.PENDING,
        TrackStatus.PENDING,
    ]
    assert store.job(job.id).state is JobState.ACTIVE

    client.file_info_calls.clear()
    result, _ = run(client, store, job.id, workers=1)
    assert [c[0] for c in client.file_info_calls] == ["2", "3"]  # скачанное не перекачивается
    assert result.finished and store.job(job.id).state is JobState.FINISHED


def test_cancel_during_retry_wait_keeps_track_pending(store: JobStore, folder: Path) -> None:
    client = FakeClient()
    client.files["1"] = [NetworkError("slow")]
    job = store.create_job(make_source(make_track("1", "a")), folder, "nq")
    cancel = threading.Event()
    threading.Timer(0.05, cancel.set).start()

    result = Downloader(client, store, job.id, cancel=cancel, retry_delays=(30,)).run()
    assert result.cancelled
    track = store.tracks(job.id)[0]
    assert track.status is TrackStatus.PENDING and track.attempts == 0


def test_leftover_part_files_are_removed(store: JobStore, folder: Path) -> None:
    client = FakeClient()
    client.files["1"] = [FakeDownload("flac", [flac_bytes()])]
    job = store.create_job(make_source(make_track("1", "a")), folder, "nq")
    leftover = folder / "Мне нравится" / ".ymd-1.part"
    foreign = folder / "Мне нравится" / "notes.part"
    leftover.parent.mkdir(parents=True)
    leftover.write_bytes(b"half")
    foreign.write_bytes(b"not ours")

    run(client, store, job.id)
    assert not leftover.exists()
    assert foreign.exists()  # чужие файлы не трогаем


# --- обложки ----------------------------------------------------------------------


def test_cover_downloaded_once_per_url_with_many_workers(store: JobStore, folder: Path) -> None:
    client = FakeClient()
    ids = [str(i) for i in range(8)]
    for i in ids:
        client.files[i] = [FakeDownload("flac", [flac_bytes()])]
    job = store.create_job(make_source(*(make_track(i, f"T{i}") for i in ids)), folder, "nq")
    result, _ = run(client, store, job.id, workers=4)
    assert result.finished
    assert client.cover_calls == [COVER_URL]


def test_cover_failure_is_a_warning(store: JobStore, folder: Path) -> None:
    client = FakeClient()
    client.cover_result = b"GIF89a"
    client.files["1"] = [FakeDownload("flac", [flac_bytes()])]
    job = store.create_job(make_source(make_track("1", "a")), folder, "nq")
    result, events = run(client, store, job.id)
    assert result.finished
    assert any(isinstance(e, Warning) and "Обложка" in e.message for e in events)
    assert FLAC(folder / "Мне нравится" / "Бюро - a.flac").pictures == []


# --- авторизация ------------------------------------------------------------------


def test_three_auth_failures_in_row_stop_job(store: JobStore, folder: Path) -> None:
    client = FakeClient()
    ids = [str(i) for i in range(5)]
    for i in ids:
        client.files[i] = [UnauthorizedError("forbidden")]
    job = store.create_job(make_source(*(make_track(i, f"T{i}") for i in ids)), folder, "nq")
    result, _ = run(client, store, job.id, workers=1)
    assert result.error == AUTH_STOPPED and not result.cancelled
    statuses = [t.status for t in store.tracks(job.id)]
    assert statuses == [TrackStatus.FAILED] * 3 + [TrackStatus.PENDING] * 2


def test_single_auth_failure_does_not_stop(store: JobStore, folder: Path) -> None:
    client = FakeClient()
    client.files["1"] = [UnauthorizedError("region")]
    client.files["2"] = [FakeDownload("flac", [flac_bytes()])]
    job = store.create_job(make_source(make_track("1", "a"), make_track("2", "b")), folder, "nq")
    result, _ = run(client, store, job.id, workers=1)
    assert result.error is None
    assert [t.status for t in store.tracks(job.id)] == [TrackStatus.FAILED, TrackStatus.DONE]


def test_workers_are_validated(store: JobStore, folder: Path) -> None:
    job = store.create_job(make_source(make_track("1", "a")), folder, "nq")
    for workers in (0, 5):
        with pytest.raises(ValueError):
            Downloader(FakeClient(), store, job.id, workers=workers)
