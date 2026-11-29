from importlib.metadata import version


def test_package_imports():
    import yandex_music_downloader_ui

    assert yandex_music_downloader_ui.__version__ == version("yandex-music-downloader-ui")


def test_dependencies_import():
    import mutagen  # noqa: F401
    import PySide6  # noqa: F401
    from yandex_music import Client  # noqa: F401
    from yandex_music.utils.decrypt import decrypt_track

    # Расшифровка требует extra [crypto]; без него decrypt_track бросит ошибку.
    assert len(decrypt_track(bytes(16), "00" * 16)) == 16
