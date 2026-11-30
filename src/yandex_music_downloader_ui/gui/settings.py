"""Настройки окна: ``settings.json`` в папке программы, рядом с ``jobs.sqlite``.

* запись через временный файл: обрыв посреди записи не портит настройки;
* битый файл не роняет программу: он сохраняется как ``settings.json.bak``,
  а программа стартует со значениями по умолчанию;
* неизвестные или неверные значения заменяются значениями по умолчанию.
"""

import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from ..core.paths import DEFAULT_ALBUM_TEMPLATE, DEFAULT_PLAYLIST_TEMPLATE, validate_template
from ..services.downloader import DEFAULT_WORKERS, MAX_WORKERS
from ..services.jobs import QUALITIES, default_db_path

SETTINGS_FILE_NAME = "settings.json"
BUBBLE_MODES = ("icon", "text", "both")

# Подписи качества в окне (решение: с форматом).
QUALITY_LABELS = {
    "lossless": "Lossless (FLAC)",
    "hq": "Высокое (AAC 256)",
    "nq": "Обычное (AAC 192)",
}


def default_music_folder() -> str:
    return str(Path.home() / "Music")


@dataclass
class Settings:
    folder: str = ""
    quality: str = "lossless"
    workers: int = DEFAULT_WORKERS
    album_template: str = DEFAULT_ALBUM_TEMPLATE
    playlist_template: str = DEFAULT_PLAYLIST_TEMPLATE
    bubble_mode: str = "icon"
    window_geometry: str | None = None  # QWidget.saveGeometry() в base64

    def __post_init__(self) -> None:
        if not self.folder:
            self.folder = default_music_folder()


def settings_path() -> Path:
    return default_db_path().parent / SETTINGS_FILE_NAME


def load_settings(path: Path | None = None) -> Settings:
    path = path or settings_path()
    if not path.exists():
        return Settings()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("ожидался объект JSON")
    except (OSError, ValueError):
        _backup_broken(path)
        return Settings()
    return _from_dict(data)


def save_settings(settings: Settings, path: Path | None = None) -> None:
    path = path or settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(asdict(settings), ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _from_dict(data: dict) -> Settings:
    defaults = Settings()
    known = {f.name for f in fields(Settings)}
    values = {k: v for k, v in data.items() if k in known}
    result = Settings(**{**asdict(defaults), **values})

    if not isinstance(result.folder, str) or not result.folder.strip():
        result.folder = defaults.folder
    if result.quality not in QUALITIES:
        result.quality = defaults.quality
    if not isinstance(result.workers, int) or not 1 <= result.workers <= MAX_WORKERS:
        result.workers = defaults.workers
    for name in ("album_template", "playlist_template"):
        try:
            validate_template(str(getattr(result, name)))
        except ValueError:
            setattr(result, name, getattr(defaults, name))
    if result.bubble_mode not in BUBBLE_MODES:
        result.bubble_mode = defaults.bubble_mode
    if result.window_geometry is not None and not isinstance(result.window_geometry, str):
        result.window_geometry = None
    return result


def _backup_broken(path: Path) -> None:
    try:
        os.replace(path, path.with_name(path.name + ".bak"))
    except OSError:
        pass
