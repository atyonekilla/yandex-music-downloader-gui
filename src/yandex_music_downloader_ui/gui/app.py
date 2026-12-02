"""Точка входа окна: ``yandex-music-downloader-ui`` или ``python -m yandex_music_downloader_ui``."""

import ctypes
import sys

from PySide6.QtWidgets import QApplication

from .. import __version__
from ..services.auth import AuthBackend, KeyringTokenStore
from . import self_check
from .badger import app_icon
from .main_window import APP_TITLE, MainWindow
from .settings import load_settings, settings_path
from .theme import apply_theme, follow_system_theme

# Без своего идентификатора Windows группирует окно с python.exe и показывает
# на панели задач значок Python.
APP_USER_MODEL_ID = "yandex-music-downloader-ui"


def set_app_user_model_id() -> bool:
    """Значок барсука на панели задач Windows. На других системах ничего не делает."""
    if sys.platform != "win32":
        return False
    try:
        shell32 = ctypes.windll.shell32
        return shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID) == 0
    except (AttributeError, OSError):
        return False


def create_window(app: QApplication) -> MainWindow:
    path = settings_path()
    colors = apply_theme(app)
    window = MainWindow(load_settings(path), path, AuthBackend(KeyringTokenStore()))
    window.apply_colors(colors)
    follow_system_theme(app, window.apply_colors)
    return window


def main() -> int:
    check, report = self_check.requested(sys.argv[1:])
    if check:
        return self_check.run(report)
    set_app_user_model_id()
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    app.setApplicationVersion(__version__)
    app.setWindowIcon(app_icon())
    window = create_window(app)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
