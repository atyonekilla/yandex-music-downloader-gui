import sqlite3
import threading
from pathlib import Path, PurePath

import pytest

from yandex_music_downloader_ui.core.links import Target, TargetKind
from yandex_music_downloader_ui.core.paths import DEFAULT_PLAYLIST_TEMPLATE, TrackMeta
from yandex_music_downloader_ui.core.tagging import TrackTags
from yandex_music_downloader_ui.services import jobs as jobs_module
from yandex_music_downloader_ui.services.jobs import (
    DUPLICATE_REASON,
    MAX_ATTEMPTS,
    PATH_TOO_LONG_ERROR,
    JobState,
    JobStore,
    JobStoreError,
    TrackStatus,
    default_db_path,
)
from yandex_music_downloader_ui.services.resolver import ResolvedTrack, Source, SourceInfo

PLAYLIST = Target(TargetKind.PLAYLIST, "lk.72973e7e-d35e-4c3b-949e-71c051ed418a")


def make_track(
    track_id: str,
    title: str,
    artists: tuple[str, ...] = ("Бюро",),
    available: bool = True,
) -> ResolvedTrack:
    meta = TrackMeta(title=title, artists=artists, playlist="Мне нравится", track_id=track_id)
    tags = TrackTags(title=title, artists=artists, url=f"https://music.yandex.ru/track/{track_id}")
    return ResolvedTrack(
        track_id=track_id,
        album_id="1",
        available=available,
        unavailable_reason=None if available else "Убран правообладателем",
        meta=meta,
        tags=tags,
        cover_url="https://example/1000x1000",
    )


def make_source(*tracks: ResolvedTrack, target: Target = PLAYLIST) -> Source:
    info = SourceInfo(
        target=target,
        title="Мне нравится",
        subtitle="Я",
        cover_url=None,
        track_count=len(tracks),
        template=DEFAULT_PLAYLIST_TEMPLATE,
    )
    return Source(info=info, tracks=tracks)


@pytest.fixture
def store(tmp_path: Path):
    with JobStore(tmp_path / "jobs.sqlite") as s:
        yield s


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    path = tmp_path / "Музыка"
    path.mkdir()
    return path


# --- создание ---------------------------------------------------------------------


def test_create_job(store: JobStore, folder: Path) -> None:
    job = store.create_job(
        make_source(make_track("1", "Всё ещё люди"), make_track("2", "Джаз")), folder, "lossless"
    )
    assert job.state is JobState.ACTIVE and job.quality == "lossless"
    assert job.folder == folder and job.template == DEFAULT_PLAYLIST_TEMPLATE
    assert job.counts[TrackStatus.PENDING] == 2 and job.total == 2

    first, second = store.tracks(job.id)
    assert first.rel_path == PurePath("Мне нравится", "Бюро - Всё ещё люди")
    assert (first.title, first.artists, first.status) == (
        "Всё ещё люди",
        "Бюро",
        TrackStatus.PENDING,
    )
    assert second.position == 1


def test_meta_and_tags_roundtrip(store: JobStore, folder: Path) -> None:
    original = make_track("7", "Песня ёЁ", artists=("Бюро", "Сестра́ Петра́"))
    job = store.create_job(make_source(original), folder, "hq")
    saved = store.tracks(job.id)[0]
    assert saved.meta == original.meta
    assert saved.tags == original.tags
    assert saved.cover_url == original.cover_url


def test_create_job_validates_input(store: JobStore, folder: Path) -> None:
    with pytest.raises(JobStoreError, match="качество"):
        store.create_job(make_source(make_track("1", "a")), folder, "ultra")
    with pytest.raises(ValueError, match="Неизвестные поля"):
        store.create_job(make_source(make_track("1", "a")), folder, "nq", template="{titel}")


def test_unavailable_track_is_skipped(store: JobStore, folder: Path) -> None:
    job = store.create_job(make_source(make_track("1", "a", available=False)), folder, "nq")
    track = store.tracks(job.id)[0]
    assert track.status is TrackStatus.SKIPPED and track.error == "Убран правообладателем"
    assert store.tracks_to_download(job.id) == []


def test_same_track_twice_is_downloaded_once(store: JobStore, folder: Path) -> None:
    job = store.create_job(
        make_source(make_track("1", "a"), make_track("2", "b"), make_track("1", "a")), folder, "nq"
    )
    tracks = store.tracks(job.id)
    assert [t.status for t in tracks] == [
        TrackStatus.PENDING,
        TrackStatus.PENDING,
        TrackStatus.SKIPPED,
    ]
    assert tracks[2].error == DUPLICATE_REASON
    assert [t.track_id for t in store.tracks_to_download(job.id)] == ["1", "2"]


def test_different_tracks_with_same_path_get_numbers(store: JobStore, folder: Path) -> None:
    job = store.create_job(
        make_source(make_track("1", "Intro"), make_track("2", "Intro"), make_track("3", "INTRO")),
        folder,
        "nq",
    )
    names = [t.rel_path.name for t in store.tracks(job.id)]
    assert names == ["Бюро - Intro", "Бюро - Intro (2)", "Бюро - INTRO (3)"]


# --- длина пути -------------------------------------------------------------------


def test_long_name_is_shortened_to_fit(tmp_path: Path) -> None:
    folder = tmp_path / "m"
    with JobStore(tmp_path / "j.sqlite", max_path=len(str(folder)) + 60) as store:
        job = store.create_job(
            make_source(make_track("1", "Я" * 200), make_track("2", "Я" * 200)), folder, "nq"
        )
        first, second = store.tracks(job.id)
        for track in (first, second):
            full = str(folder / track.rel_path) + ".flac"
            assert len(full) <= store.max_path
            assert track.status is TrackStatus.PENDING
        assert first.rel_path.name.startswith("Бюро - ЯЯЯ")
        assert second.rel_path.name.endswith(" (2)")


def test_path_that_cannot_fit_fails_without_retries(tmp_path: Path) -> None:
    folder = tmp_path / ("x" * 50)
    with JobStore(tmp_path / "j.sqlite", max_path=len(str(folder)) + 10) as store:
        job = store.create_job(make_source(make_track("1", "a")), folder, "nq")
        track = store.tracks(job.id)[0]
        assert track.status is TrackStatus.FAILED and track.error == PATH_TOO_LONG_ERROR
        assert track.attempts == MAX_ATTEMPTS
        assert store.tracks_to_download(job.id) == []


# --- отметки и продолжение --------------------------------------------------------


def test_resume_after_crash(tmp_path: Path, folder: Path) -> None:
    db = tmp_path / "jobs.sqlite"
    store = JobStore(db)
    job = store.create_job(
        make_source(*(make_track(str(i), f"T{i}") for i in range(5))), folder, "nq"
    )
    tracks = store.tracks(job.id)
    for track in tracks[:2]:
        final = PurePath(str(track.rel_path) + ".m4a")
        (folder / final).parent.mkdir(parents=True, exist_ok=True)
        (folder / final).write_bytes(b"audio")
        store.mark_done(job.id, track.position, final)
    store.mark_skipped(job.id, tracks[2].position, "Уже был на диске")
    store.close()  # «обрыв»

    with JobStore(db) as reopened:
        [unfinished] = reopened.unfinished_jobs()
        assert unfinished.id == job.id
        assert unfinished.counts[TrackStatus.DONE] == 2
        assert unfinished.counts[TrackStatus.SKIPPED] == 1
        assert [t.position for t in reopened.tracks_to_download(job.id)] == [3, 4]


def test_done_track_without_file_is_downloaded_again(store: JobStore, folder: Path) -> None:
    job = store.create_job(make_source(make_track("1", "a"), make_track("2", "b")), folder, "nq")
    first, second = store.tracks(job.id)
    kept = PurePath(str(first.rel_path) + ".mp3")
    (folder / kept).parent.mkdir(parents=True, exist_ok=True)
    (folder / kept).write_bytes(b"x")
    store.mark_done(job.id, first.position, kept)
    store.mark_done(job.id, second.position, PurePath(str(second.rel_path) + ".mp3"))  # файла нет

    assert [t.position for t in store.tracks_to_download(job.id)] == [1]
    statuses = {t.position: t.status for t in store.tracks(job.id)}
    assert statuses == {0: TrackStatus.DONE, 1: TrackStatus.PENDING}


def test_failed_tracks_are_retried_up_to_limit(store: JobStore, folder: Path) -> None:
    job = store.create_job(make_source(make_track("1", "a")), folder, "nq")
    for attempt in range(1, MAX_ATTEMPTS + 1):
        assert len(store.tracks_to_download(job.id)) == 1
        store.mark_failed(job.id, 0, f"Ошибка сети {attempt}")
    track = store.tracks(job.id)[0]
    assert track.attempts == MAX_ATTEMPTS and track.error == f"Ошибка сети {MAX_ATTEMPTS}"
    assert store.tracks_to_download(job.id) == []

    assert store.retry_failed(job.id) == 1
    again = store.tracks_to_download(job.id)
    assert len(again) == 1 and again[0].attempts == 0 and again[0].error is None


def test_marks_from_several_threads(store: JobStore, folder: Path) -> None:
    job = store.create_job(
        make_source(*(make_track(str(i), f"T{i}") for i in range(200))), folder, "nq"
    )
    positions = [t.position for t in store.tracks(job.id)]

    def worker(chunk: list[int]) -> None:
        for position in chunk:
            store.mark_failed(job.id, position, "x")
            store.mark_skipped(job.id, position, "ok")

    threads = [threading.Thread(target=worker, args=(positions[i::4],)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert store.job(job.id).counts[TrackStatus.SKIPPED] == 200


# --- поиск, история, удаление -----------------------------------------------------


def test_find_job_for_same_link_and_folder(store: JobStore, folder: Path, tmp_path: Path) -> None:
    job = store.create_job(make_source(make_track("1", "a")), folder, "nq")
    assert store.find_job(PLAYLIST, folder).id == job.id
    assert store.find_job(PLAYLIST, Path(str(folder) + "\\.")).id == job.id  # тот же путь
    assert store.find_job(PLAYLIST, tmp_path / "other") is None
    assert store.find_job(Target(TargetKind.ALBUM, "1"), folder) is None

    store.finish_job(job.id)
    assert store.find_job(PLAYLIST, folder) is None
    assert store.unfinished_jobs() == []
    assert [j.id for j in store.all_jobs()] == [job.id]  # история хранится

    store.reopen_job(job.id)
    assert store.find_job(PLAYLIST, folder).id == job.id


def test_delete_job_removes_tracks(store: JobStore, folder: Path) -> None:
    job = store.create_job(make_source(make_track("1", "a")), folder, "nq")
    store.delete_job(job.id)
    assert store.all_jobs() == [] and store.tracks(job.id) == []
    with pytest.raises(JobStoreError):
        store.job(job.id)


# --- база -------------------------------------------------------------------------


def test_newer_schema_is_rejected(tmp_path: Path) -> None:
    db = tmp_path / "jobs.sqlite"
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA user_version = 99")
    conn.close()
    with pytest.raises(JobStoreError, match="более новой версией"):
        JobStore(db)


def test_reopen_keeps_schema(tmp_path: Path, folder: Path) -> None:
    db = tmp_path / "jobs.sqlite"
    with JobStore(db) as first:
        first.create_job(make_source(make_track("1", "a")), folder, "nq")
    with JobStore(db) as second:
        assert len(second.all_jobs()) == 1


def test_default_db_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(jobs_module.os, "name", "nt")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert default_db_path() == tmp_path / "yandex-music-downloader-ui" / "jobs.sqlite"
