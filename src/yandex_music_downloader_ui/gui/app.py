"""Точка входа окна: ``yandex-music-downloader-ui`` или ``python -m yandex_music_downloader_ui``."""

import sys

from PySide6.QtWidgets import QApplication

from .. import __version__
from ..services.auth import AuthBackend, KeyringTokenStore
from .badger import app_icon
from .main_window import APP_TITLE, MainWindow
from .settings import load_settings, settings_path
from .theme import apply_theme, follow_system_theme


def create_window(app: QApplication) -> MainWindow:
    path = settings_path()
    colors = apply_theme(app)
    window = MainWindow(load_settings(path), path, AuthBackend(KeyringTokenStore()))
    window.apply_colors(colors)
    follow_system_theme(app, window.apply_colors)
    return window


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    app.setApplicationVersion(__version__)
    app.setWindowIcon(app_icon())
    window = create_window(app)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
