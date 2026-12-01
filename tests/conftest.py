import os

# Тесты окна работают без экрана. Шрифты Windows — чтобы текст не был квадратиками
# на снимках (на сами проверки не влияет).
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_real_app_data(tmp_path_factory, monkeypatch):
    """База заданий и прочие файлы программы — во временной папке, не в настоящей."""
    base = tmp_path_factory.mktemp("appdata")
    monkeypatch.setenv("APPDATA", str(base))
    monkeypatch.setenv("XDG_DATA_HOME", str(base))


@pytest.fixture(autouse=True)
def _quit_without_asking(monkeypatch):
    """Закрытие окна во время загрузки не показывает настоящий вопрос (он бы ждал щелчка)."""
    from yandex_music_downloader_ui.gui.main_window import MainWindow

    monkeypatch.setattr(MainWindow, "_ask_quit", lambda self, phase: True)
