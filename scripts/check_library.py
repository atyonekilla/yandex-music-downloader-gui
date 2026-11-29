"""Проверка библиотеки yandex-music на реальном аккаунте, без GUI.

1. Вход через OAuth Device Flow (или токен из переменной YANDEX_MUSIC_TOKEN).
2. Печать аккаунта и наличия Плюса.
3. Для каждой переданной ссылки на трек: таблица «запрошенное качество → что
   отдал сервер», затем скачивание лучшего варианта и проверка расшифровки.

Токен никуда не сохраняется и не печатается.

Запуск:
    .venv\\Scripts\\python scripts\\check_library.py
    .venv\\Scripts\\python scripts\\check_library.py --url URL1 URL2 URL3
    .venv\\Scripts\\python scripts\\check_library.py --no-download --url URL1 URL2
    .venv\\Scripts\\python scripts\\check_library.py --resolve URL1 URL2 [--limit 20]
    .venv\\Scripts\\python scripts\\check_library.py --download URL --folder D:\\Music

4. --resolve: для ссылок на трек, альбом, артиста или плейлист показывает, что найдёт
   resolver (заголовок, число треков, недоступные, первые пути). Ничего не качает.
5. --download: создаёт задание в базе (или продолжает незавершённое для той же ссылки
   и папки) и качает его. Ctrl+C — отмена; повторный запуск той же команды продолжает.
"""

import argparse
import os
import re
import sys
import threading
from pathlib import Path

from yandex_music import Client, DeviceCode, FileDownloadInfo
from yandex_music.exceptions import DeviceAuthError, YandexMusicError

from yandex_music_downloader_ui.core.links import parse_link
from yandex_music_downloader_ui.core.paths import build_path
from yandex_music_downloader_ui.services.client import AuthError
from yandex_music_downloader_ui.services.downloader import (
    Downloader,
    JobFinished,
    JobStarted,
    TrackDone,
    TrackFailed,
    TrackSkipped,
)
from yandex_music_downloader_ui.services.downloader import Warning as DownloadWarning
from yandex_music_downloader_ui.services.jobs import JobStore
from yandex_music_downloader_ui.services.resolver import (
    ResolvedTrack,
    ResolveError,
    preview,
    resolve,
)

TRACK_ID_RE = re.compile(r"(?:^|track/)(\d+)/?$")
DEFAULT_OUT_DIR = Path("downloads")

# (подпись, quality, codecs). codecs=None — все кодеки, которые знает библиотека.
# Последняя строка разрешает серверу только FLAC: так видно, есть ли lossless вообще.
PROBES: list[tuple[str, str, list[str] | None]] = [
    ("lossless", "lossless", None),
    ("hq", "hq", None),
    ("nq", "nq", None),
    ("lossless, только flac", "lossless", ["flac", "flac-mp4"]),
]

# Сигнатуры контейнеров: если файл не расшифрован, ни одна не совпадёт.
EXTENSIONS = {"flac": ".flac", "mp3": ".mp3", "mp4": ".m4a"}


def detect_container(data: bytes) -> str | None:
    if data.startswith(b"fLaC"):
        return "flac"
    if data.startswith(b"ID3") or data[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "mp3"
    if data[4:8] == b"ftyp":
        return "mp4"
    return None


def parse_track_id(url: str) -> str:
    match = TRACK_ID_RE.search(url.split("?")[0].strip())
    if not match:
        raise ValueError(f"Не похоже на ссылку на трек: {url}")
    return match.group(1)


def login() -> Client:
    token = os.getenv("YANDEX_MUSIC_TOKEN", "").strip()
    if token:
        print("Использую токен из YANDEX_MUSIC_TOKEN")
        return Client(token).init()

    def on_code(code: DeviceCode) -> None:
        print()
        print(f"  1. Откройте: {code.verification_url}")
        print(f"  2. Введите код: {code.user_code}")
        print(f"  Код действует {code.expires_in // 60} мин. Ctrl+C — отмена.")
        print()

    client = Client()
    print("Вход через Яндекс (Device Flow)...")
    client.device_auth(on_code=on_code)
    print("Вход подтверждён")
    return client.init()


def print_account(client: Client) -> None:
    status = client.account_status()
    if status is None or status.account is None:
        print("Не удалось получить статус аккаунта")
        return
    acc = status.account
    name = acc.display_name or acc.full_name or acc.login or f"uid {acc.uid}"
    has_plus = bool(status.plus and status.plus.has_plus)
    print(f"Аккаунт: {name}")
    print(f"Плюс:    {'да' if has_plus else 'нет (lossless будет недоступен)'}")


def request_file_info(
    client: Client, track_id: str, quality: str, codecs: list[str] | None
) -> FileDownloadInfo | None:
    file_info = client.tracks_file_info(
        track_id, quality=quality, codecs=codecs, transport="encraw"
    )
    return file_info.download_info if file_info else None


def quality_rank(info: FileDownloadInfo) -> tuple[int, int]:
    """Чем больше, тем лучше: сначала lossless-кодеки, потом битрейт."""
    return (1 if info.codec.startswith("flac") else 0, info.bitrate or 0)


def check_track(client: Client, url: str, out_dir: Path, download: bool) -> bool:
    track_id = parse_track_id(url)
    tracks = client.tracks([track_id])
    if not tracks:
        print(f"\nТрек {track_id} не найден")
        return False
    track = tracks[0]
    artists = ", ".join(a.name for a in track.artists if a.name)
    print(f"\nТрек: {artists} — {track.title} (id {track_id})")

    print(f"  {'запрошено':<22} {'получено':<10} {'кодек':<12} {'кбит/с':>7}")
    variants: list[FileDownloadInfo] = []
    for label, quality, codecs in PROBES:
        try:
            info = request_file_info(client, track_id, quality, codecs)
        except YandexMusicError as exc:
            print(f"  {label:<22} ошибка: {type(exc).__name__}: {exc}")
            continue
        if info is None:
            print(f"  {label:<22} нет ответа")
            continue
        variants.append(info)
        print(f"  {label:<22} {info.quality:<10} {info.codec:<12} {info.bitrate or '—':>7}")

    if not variants:
        print("  Сервер не вернул ни одного варианта")
        return False
    if not download:
        return True

    info = max(variants, key=quality_rank)
    print(f"  Скачиваю лучший: {info.quality} / {info.codec}...")
    data = info.download_bytes()
    container = detect_container(data)
    size = f"{len(data) / 1024 / 1024:.1f} МБ"
    if container is None:
        print(f"  ОШИБКА: файл ({size}) не распознан — похоже, расшифровка не сработала")
        return False

    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"check_{track_id}{EXTENSIONS[container]}"
    path.write_bytes(data)
    print(f"  {container}, {size}, расшифрован корректно → {path.resolve()}")
    return True


def check_resolve(client: Client, url: str, limit: int) -> bool:
    """Что найдёт resolver по ссылке: заголовок и первые треки с путями. Ничего не качает."""
    target = parse_link(url)
    print(f"\n{url}\n  Тип: {target.kind.value}, id {target.id}", end="")
    print(f", владелец {target.owner}" if target.owner else "")

    info = preview(client, target)
    count = (
        f"альбомов: {info.album_count}"
        if info.album_count is not None
        else f"треков: {info.track_count}"
    )
    print(f"  Предпросмотр: «{info.title}» / {info.subtitle or '—'}, {count}")
    print(f"  Обложка: {info.cover_url or '—'}")

    def on_progress(done: int, total: int | None) -> None:
        print(f"\r  Получаю список: {done}/{total if total is not None else '?'}", end="")

    source = resolve(client, target, on_progress)
    print()
    tracks = source.tracks
    unavailable = [t for t in tracks if not t.available]
    print(f"  Список: {len(tracks)} треков, недоступно {len(unavailable)}")
    print(f"  Шаблон: {source.info.template}")
    if tracks:
        print_album_dates(client, tracks[0])
    for track in tracks[:limit]:
        mark = "  " if track.available else "✗ "
        path = build_path(source.info.template, track.meta)
        print(f"    {mark}{path.as_posix()}")
        if not track.available:
            print(f"        причина: {track.unavailable_reason}")
    if len(tracks) > limit:
        print(f"    … и ещё {len(tracks) - limit}")
    return True


def print_album_dates(client: Client, track: ResolvedTrack) -> None:
    """Сырые поля дат альбома первого трека и что из них выбрал resolver."""
    full = client.albums_with_tracks(track.album_id) if track.album_id else None
    raw = client.tracks([track.track_id])
    pub_date = raw[0].pub_date if raw else None
    if full is None:
        print("  Даты: альбом не найден")
        return
    print(
        f"  Даты альбома {full.id}: year={full.year}, "
        f"original_release_year={full.original_release_year}, "
        f"release_date={full.release_date}, start_date={full.start_date}; "
        f"pub_date трека={pub_date}"
    )
    print(f"  Выбрано: год={track.tags.year}, дата={track.tags.release_date}")


def check_download(client: Client, url: str, folder: Path, quality: str, workers: int) -> bool:
    """Создаёт (или продолжает) задание и качает его, печатая события. Ctrl+C — отмена."""
    target = parse_link(url)
    folder = folder.resolve()
    with JobStore() as store:
        job = store.find_job(target, folder)
        if job is not None:
            print(f"\nПродолжаю задание #{job.id} «{job.title}» ({job.quality}) → {job.folder}")
        else:
            print(f"\nПолучаю список: {url}")
            source = resolve(
                client, target, lambda d, t: print(f"\r  {d}/{t if t else '?'}", end="")
            )
            print()
            job = store.create_job(source, folder, quality)
            print(f"Создано задание #{job.id} «{job.title}» ({quality}) → {job.folder}")
        print(f"База заданий: {store.path}")

        titles = {t.position: f"{t.artists} - {t.title}" for t in store.tracks(job.id)}
        done = 0

        def on_event(event: object) -> None:
            nonlocal done
            if isinstance(event, JobStarted):
                print(f"Всего {event.total}, осталось скачать {event.to_download}")
            elif isinstance(event, TrackDone):
                done += 1
                size = event.size / 1024 / 1024
                rate = f"{event.bitrate} кбит/с" if event.bitrate else "lossless"
                print(
                    f"  ✓ {done}. {event.path.as_posix()}  [{event.codec}, {rate}, {size:.1f} МБ]"
                )
            elif isinstance(event, TrackSkipped):
                print(f"  ⏭ {titles.get(event.position)}: {event.reason}")
            elif isinstance(event, TrackFailed):
                print(
                    f"  ✗ {titles.get(event.position)}: {event.error} "
                    f"(осталось попыток: {event.attempts_left})"
                )
            elif isinstance(event, DownloadWarning):
                print(f"  ! {event.message}")

        cancel = threading.Event()
        downloader = Downloader(
            client, store, job.id, workers=workers, on_event=on_event, cancel=cancel
        )
        results: list[JobFinished] = []
        thread = threading.Thread(target=lambda: results.append(downloader.run()))
        thread.start()
        try:
            while thread.is_alive():
                thread.join(0.2)
        except KeyboardInterrupt:
            print("\nОтмена: жду треки, которые уже качаются…")
            cancel.set()
            thread.join()

        if not results:
            print("Загрузка прервалась с ошибкой (см. выше)")
            return False
        result = results[0]
        counts = ", ".join(f"{s.value}: {n}" for s, n in result.counts.items() if n)
        state = "завершено" if result.finished else "не завершено"
        if result.cancelled:
            state += ", отменено — запустите ту же команду, чтобы продолжить"
        print(f"Итог: {counts} ({state})")
        if result.error:
            print(f"Остановлено: {result.error}")
        return result.finished


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="Проверка yandex-music на реальном аккаунте")
    parser.add_argument(
        "--url",
        nargs="+",
        default=[],
        metavar="URL",
        help="Одна или несколько ссылок на треки (или их ID)",
    )
    parser.add_argument(
        "--no-download",
        action="store_true",
        help="Только опросить качества, ничего не скачивать",
    )
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_DIR, help="Папка для файлов")
    parser.add_argument(
        "--resolve",
        nargs="+",
        default=[],
        metavar="URL",
        help="Ссылки на что угодно: показать, что найдёт resolver (ничего не качает)",
    )
    parser.add_argument(
        "--limit", type=int, default=10, help="Сколько треков показывать в --resolve"
    )
    parser.add_argument(
        "--download", metavar="URL", help="Скачать по ссылке через задание (Ctrl+C — отмена)"
    )
    parser.add_argument("--folder", type=Path, default=DEFAULT_OUT_DIR, help="Папка для --download")
    parser.add_argument("--quality", choices=("lossless", "hq", "nq"), default="lossless")
    parser.add_argument("--workers", type=int, default=2, choices=range(1, 5))
    args = parser.parse_args()

    try:
        client = login()
        print_account(client)
        if args.download:
            ok = check_download(client, args.download, args.folder, args.quality, args.workers)
            return 0 if ok else 1
        failed = 0
        for url in args.resolve:
            try:
                check_resolve(client, url, args.limit)
            except (ResolveError, AuthError, YandexMusicError, ValueError) as exc:
                print(f"\n  Ошибка: {type(exc).__name__}: {exc}")
                failed += 1
        if args.resolve and not args.url:
            print(f"\nГотово: ссылок {len(args.resolve)}, с ошибками {failed}")
            return 0 if failed == 0 else 1
        if not args.url:
            print("\nСсылки не переданы — проверка треков пропущена (--url ... или --resolve ...)")
            return 0
        for url in args.url:
            try:
                ok = check_track(client, url, args.out, download=not args.no_download)
            except (YandexMusicError, ValueError) as exc:
                print(f"\n{url}\n  Ошибка: {type(exc).__name__}: {exc}")
                ok = False
            failed += 0 if ok else 1
        print(f"\nГотово: треков {len(args.url)}, с ошибками {failed}")
        return 0 if failed == 0 else 1
    except KeyboardInterrupt:
        print("\nОтменено")
        return 130
    except DeviceAuthError as exc:
        print(f"\nВход не выполнен: {exc}")
        return 1
    except (YandexMusicError, ValueError) as exc:
        print(f"\nОшибка: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
