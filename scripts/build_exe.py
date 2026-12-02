"""Сборка YandexMusicDownloader.exe (PyInstaller, один файл) и проверка результата.

Запуск из корня репозитория:
    .venv\\Scripts\\python -m pip install -e ".[build]"
    .venv\\Scripts\\python scripts\\build_exe.py

Что делает:
1. Рисует значок ``.ico`` из того же барсука, что и в окне (``app_icon``).
2. Пишет свойства файла (название, версия) для «Свойства → Подробно».
3. Собирает ``dist\\YandexMusicDownloader.exe``.
4. Запускает его с ``--self-check``: расшифровка, теги, хранилище токена, сертификаты,
   окно. Токен при этом не читается.

Всё промежуточное — в ``build\\exe``; ``.spec`` и ``.ico`` в репозиторий не попадают.
"""

import os
import struct
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QIODevice  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

from yandex_music_downloader_ui import __version__  # noqa: E402
from yandex_music_downloader_ui.gui.badger import ICON_SIZES, face_pixmap  # noqa: E402

NAME = "YandexMusicDownloader"
TITLE = "Yandex Music Downloader"
WORK = REPO / "build" / "exe"
DIST = REPO / "dist"
EXE = DIST / f"{NAME}.exe"
SELF_CHECK_TIMEOUT_S = 120

ENTRY = """import sys

from yandex_music_downloader_ui.gui.app import main

sys.exit(main())
"""

# Тяжёлое и ненужное: программа использует только QtCore/QtGui/QtWidgets.
EXCLUDES = (
    "tkinter",
    "unittest",
    "pydoc",
    "PySide6.QtNetwork",
    "PySide6.QtOpenGL",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtXml",
    "PySide6.QtDBus",
    "PySide6.QtPdf",
)


def write_icon(path: Path) -> None:
    """ICO из PNG-картинок всех размеров (так умеет Windows Vista и новее)."""
    images = []
    for size in ICON_SIZES:
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        assert face_pixmap(size).save(buffer, "PNG")
        images.append((size, bytes(buffer.data())))
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = len(header) + 16 * len(images)
    entries, blobs = b"", b""
    for size, png in images:
        side = 0 if size >= 256 else size  # 0 в ICO значит 256
        entries += struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(png), offset)
        blobs += png
        offset += len(png)
    path.write_bytes(header + entries + blobs)


def write_version_file(path: Path) -> None:
    parts = [int(p) for p in __version__.split(".")] + [0] * 4
    numbers = tuple(parts[:4])
    strings = {
        "CompanyName": "",
        "FileDescription": TITLE,
        "FileVersion": __version__,
        "InternalName": NAME,
        "OriginalFilename": f"{NAME}.exe",
        "ProductName": TITLE,
        "ProductVersion": __version__,
        "LegalCopyright": "MIT License",
    }
    items = ",\n".join(f"          StringStruct({k!r}, {v!r})" for k, v in strings.items())
    path.write_text(
        f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, mask=0x3f, flags=0x0,
                    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('041904B0', [
{items}
    ])]),
    VarFileInfo([VarStruct('Translation', [0x0419, 1200])])
  ]
)
""",
        encoding="utf-8",
    )


def build() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    icon, version, entry = WORK / f"{NAME}.ico", WORK / "version.txt", WORK / "entry.py"
    app = QGuiApplication.instance() or QGuiApplication([])  # нужен для рисования значка
    write_icon(icon)
    del app
    write_version_file(version)
    entry.write_text(ENTRY, encoding="utf-8")
    args = [
        sys.executable, "-m", "PyInstaller", str(entry),
        "--noconfirm", "--clean", "--onefile", "--windowed",
        "--name", NAME, "--icon", str(icon), "--version-file", str(version),
        "--paths", str(REPO / "src"),
        "--workpath", str(WORK / "work"), "--specpath", str(WORK), "--distpath", str(DIST),
    ]  # fmt: skip
    for module in EXCLUDES:
        args += ["--exclude-module", module]
    print("Сборка…", flush=True)
    subprocess.run(args, check=True, cwd=REPO)


def self_check() -> bool:
    report = WORK / "self-check.txt"
    report.unlink(missing_ok=True)
    started = time.monotonic()
    result = subprocess.run(
        [str(EXE), "--self-check", str(report)], timeout=SELF_CHECK_TIMEOUT_S, check=False
    )
    elapsed = time.monotonic() - started
    text = report.read_text(encoding="utf-8") if report.exists() else "(отчёта нет)\n"
    print(f"\nПроверка exe ({elapsed:.1f} с, код {result.returncode}):\n{text}", end="")
    return result.returncode == 0


def main() -> int:
    build()
    size_mb = EXE.stat().st_size / 1024 / 1024
    print(f"\nГотово: {EXE} ({size_mb:.1f} МБ)")
    return 0 if self_check() else 1


if __name__ == "__main__":
    sys.exit(main())
