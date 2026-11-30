import json
from pathlib import Path

import pytest

from yandex_music_downloader_ui.core.paths import DEFAULT_ALBUM_TEMPLATE, DEFAULT_PLAYLIST_TEMPLATE
from yandex_music_downloader_ui.gui import settings as settings_module
from yandex_music_downloader_ui.gui.settings import (
    QUALITY_LABELS,
    Settings,
    load_settings,
    save_settings,
    settings_path,
)


def test_defaults_when_file_missing(tmp_path: Path) -> None:
    s = load_settings(tmp_path / "settings.json")
    assert s.quality == "lossless" and s.workers == 2 and s.bubble_mode == "icon"
    assert s.folder.endswith("Music")
    assert s.album_template == DEFAULT_ALBUM_TEMPLATE
    assert s.playlist_template == DEFAULT_PLAYLIST_TEMPLATE
    assert s.window_geometry is None


def test_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "sub" / "settings.json"
    original = Settings(
        folder=r"D:\Музыка", quality="hq", workers=4, bubble_mode="both", window_geometry="AAA="
    )
    save_settings(original, path)
    assert load_settings(path) == original
    assert "Музыка" in path.read_text(encoding="utf-8")  # без \u-экранирования
    assert not path.with_name("settings.json.tmp").exists()


def test_broken_file_is_backed_up(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text("{ это не json", encoding="utf-8")
    assert load_settings(path) == Settings()
    assert not path.exists()
    assert path.with_name("settings.json.bak").read_text(encoding="utf-8") == "{ это не json"


@pytest.mark.parametrize("content", ["[]", '"строка"', "42"])
def test_not_an_object_is_backed_up(tmp_path: Path, content: str) -> None:
    path = tmp_path / "settings.json"
    path.write_text(content, encoding="utf-8")
    assert load_settings(path) == Settings()
    assert path.with_name("settings.json.bak").exists()


def test_invalid_values_replaced_with_defaults(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps(
            {
                "folder": "   ",
                "quality": "ultra",
                "workers": 9,
                "album_template": "{titel}",
                "playlist_template": "../{title}",
                "bubble_mode": "loud",
                "window_geometry": 123,
                "unknown_key": "ignored",
            }
        ),
        encoding="utf-8",
    )
    assert load_settings(path) == Settings()


def test_valid_custom_template_kept(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"album_template": "{album}/{title}"}), encoding="utf-8")
    assert load_settings(path).album_template == "{album}/{title}"


def test_quality_labels_cover_all_qualities() -> None:
    assert QUALITY_LABELS == {
        "lossless": "Lossless (FLAC)",
        "hq": "Высокое (AAC 256)",
        "nq": "Обычное (AAC 192)",
    }


def test_settings_file_next_to_jobs_db(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        settings_module, "default_db_path", lambda: tmp_path / "app" / "jobs.sqlite"
    )
    assert settings_path() == tmp_path / "app" / "settings.json"
