"""Проверка собранного exe: ``YandexMusicDownloader.exe --self-check [отчёт.txt]``.

Ловит то, что чаще всего ломается в сборке: модуль не попал в exe и программа
падает только у пользователя. Окно создаётся без показа на экране, ничего не качается,
токен не читается (используется хранилище в памяти).

Код выхода 0 — всё в порядке. В exe без консоли нет stdout, поэтому отчёт
пишется в файл, если путь передан.
"""

import os
import sys
import traceback
from collections.abc import Callable
from pathlib import Path

FLAG = "--self-check"


def _check_decrypt() -> None:
    # yandex_music импортирует cryptography только внутри decrypt_track — проверяем делом.
    from yandex_music.utils.decrypt import decrypt_track

    key = "00112233445566778899aabbccddeeff"
    data = b"badger" * 100
    assert decrypt_track(decrypt_track(data, key), key) == data


def _check_tags() -> None:
    import mutagen.flac  # noqa: F401
    import mutagen.id3  # noqa: F401
    import mutagen.mp3  # noqa: F401
    import mutagen.mp4  # noqa: F401


def _check_keyring() -> None:
    import keyring
    from keyring.backends import fail

    backend = keyring.get_keyring()
    assert not isinstance(backend, fail.Keyring), f"нет хранилища: {backend!r}"
    if sys.platform == "win32":
        # Цепочка хранилищ (ChainerBackend) тоже годится, если в ней есть хранилище Windows.
        names = {type(b).__name__ for b in getattr(backend, "backends", [backend])}
        assert "WinVaultKeyring" in names, f"нет хранилища Windows: {sorted(names)}"


def _check_certificates() -> None:
    import certifi

    assert Path(certifi.where()).is_file(), "нет файла сертификатов"


def _check_window() -> None:
    from PySide6.QtWidgets import QApplication

    from ..services.auth import AuthBackend, MemoryTokenStore
    from .badger import app_icon
    from .main_window import MainWindow
    from .settings import Settings
    from .theme import apply_theme

    app = QApplication.instance() or QApplication([sys.argv[0]])
    assert not app_icon().isNull(), "пустой значок"
    colors = apply_theme(app)
    window = MainWindow(Settings(), None, AuthBackend(MemoryTokenStore()))
    window.apply_colors(colors)
    window.show()
    app.processEvents()
    window.close()


CHECKS: tuple[tuple[str, Callable[[], None]], ...] = (
    ("расшифровка", _check_decrypt),
    ("теги", _check_tags),
    ("хранилище токена", _check_keyring),
    ("сертификаты", _check_certificates),
    ("окно", _check_window),
)


def run(report: Path | None = None) -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    lines: list[str] = []
    failed = 0
    for name, check in CHECKS:
        try:
            check()
        except Exception as exc:  # noqa: BLE001 — отчёт о любой поломке
            failed += 1
            lines.append(f"FAIL {name}: {exc!r}")
            lines.append(traceback.format_exc().rstrip())
        else:
            lines.append(f"ok   {name}")
    lines.append("ИТОГ: " + ("всё в порядке" if not failed else f"ошибок {failed}"))
    text = "\n".join(lines) + "\n"
    if report is not None:
        report.write_text(text, encoding="utf-8")
    if sys.stdout is not None:
        sys.stdout.write(text)
    return 1 if failed else 0


def requested(argv: list[str]) -> tuple[bool, Path | None]:
    """Есть ли ключ ``--self-check`` и куда писать отчёт."""
    if FLAG not in argv:
        return False, None
    rest = argv[argv.index(FLAG) + 1 :]
    return True, Path(rest[0]) if rest else None
