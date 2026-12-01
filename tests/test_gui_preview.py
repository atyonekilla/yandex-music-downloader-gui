"""Предпросмотр ссылки (шаг 4.3): задержка, ошибки, устаревшие ответы, обложка. Без сети."""

import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from fake_auth import FakeAuth
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QColor, QImage

from yandex_music_downloader_ui.core.links import Target, TargetKind
from yandex_music_downloader_ui.gui.main_window import EMPTY_TITLE, MainWindow
from yandex_music_downloader_ui.gui.preview import (
    AUTH_EXPIRED,
    INVALID_LINK,
    NEED_LOGIN,
    NO_NETWORK,
    LinkPreview,
    PreviewStatus,
    describe,
    plural,
)
from yandex_music_downloader_ui.gui.settings import Settings
from yandex_music_downloader_ui.gui.workers import TaskRunner
from yandex_music_downloader_ui.services.client import AuthError
from yandex_music_downloader_ui.services.resolver import (
    ResolveError,
    ResolveNetworkError,
    SourceInfo,
)

ALBUM = "https://music.yandex.ru/album/20353"
ALBUM2 = "https://music.yandex.ru/album/777"
COVER = "https://avatars.yandex.net/get-music-content/a/1000x1000"


def info(target: Target, **kw) -> SourceInfo:
    fields = dict(
        target=target, title="Elephant", subtitle="The White Stripes", cover_url=COVER,
        track_count=15, template="{title}", year=2003,
    )  # fmt: skip
    fields.update(kw)
    return SourceInfo(**fields)


def png() -> bytes:
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor("#E24B4A"))
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buf, "PNG")
    return bytes(data)


class FakeYandex:
    """preview_fn и fetch_cover: записывают вызовы, умеют ошибаться и «зависать»."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.covers: list[str] = []
        self.errors: dict[str, Exception] = {}
        self.hold: dict[str, threading.Event] = {}

    def preview(self, client, target: Target) -> SourceInfo:
        self.calls.append(target.id)
        if target.id in self.hold:
            self.hold[target.id].wait(5)
        if target.id in self.errors:
            raise self.errors[target.id]
        return info(target, title=f"Альбом {target.id}")

    def fetch_cover(self, client, url: str) -> bytes:
        self.covers.append(url)
        return png()


@pytest.fixture
def yandex() -> FakeYandex:
    return FakeYandex()


@pytest.fixture
def runner():
    r = TaskRunner()
    yield r
    r.shutdown(2000)


@pytest.fixture
def ctl(runner, yandex: FakeYandex) -> LinkPreview:
    c = LinkPreview(runner, yandex.preview, yandex.fetch_cover, delay_ms=30)
    c.client = SimpleNamespace()
    return c


def status(ctl: LinkPreview) -> PreviewStatus:
    return ctl.state.status


# --- контроллер ---------------------------------------------------------------------


def test_debounce_one_request(ctl: LinkPreview, yandex: FakeYandex, qtbot) -> None:
    for text in ("https://music.yandex.ru/album/2", "https://music.yandex.ru/album/20", ALBUM):
        ctl.set_text(text)
    assert yandex.calls == []
    qtbot.waitUntil(lambda: status(ctl) is PreviewStatus.READY)
    assert yandex.calls == ["20353"]
    assert ctl.state.info.title == "Альбом 20353"


def test_same_link_with_params_not_requested_again(ctl, yandex, qtbot) -> None:
    ctl.set_text(ALBUM)
    ctl.check_now()
    qtbot.waitUntil(lambda: status(ctl) is PreviewStatus.READY)
    ctl.set_text(ALBUM + "?utm_source=web")
    ctl.check_now()  # Enter всё же проверяет заново
    ctl.set_text(ALBUM + "?utm_source=x")
    qtbot.wait(80)
    assert yandex.calls == ["20353", "20353"]


def test_invalid_link_without_network(ctl: LinkPreview, yandex: FakeYandex) -> None:
    ctl.set_text("https://example.com/album/1")
    ctl.check_now()
    assert status(ctl) is PreviewStatus.INVALID and ctl.state.message == INVALID_LINK
    assert yandex.calls == []


def test_empty_resets_immediately(ctl: LinkPreview) -> None:
    ctl.set_text("abc")
    ctl.check_now()
    ctl.set_text("   ")
    assert status(ctl) is PreviewStatus.EMPTY


def test_need_login_then_checks_after_login(ctl, yandex, qtbot) -> None:
    ctl.client = None
    ctl.set_text(ALBUM)
    ctl.check_now()
    assert status(ctl) is PreviewStatus.NEED_LOGIN and ctl.state.message == NEED_LOGIN
    assert yandex.calls == []
    ctl.set_client(SimpleNamespace())
    qtbot.waitUntil(lambda: status(ctl) is PreviewStatus.READY)
    ctl.set_client(None)
    assert status(ctl) is PreviewStatus.NEED_LOGIN


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (ResolveError("Альбом не найден"), "Альбом не найден"),
        (ResolveNetworkError("Ошибка сети: timeout"), NO_NETWORK),
        (AuthError("x"), AUTH_EXPIRED),
        (RuntimeError("странное"), "Не получилось открыть ссылку: странное"),
    ],
)
def test_errors(ctl, yandex, qtbot, error: Exception, message: str) -> None:
    yandex.errors["20353"] = error
    expired: list[bool] = []
    ctl.auth_expired.connect(lambda: expired.append(True))
    ctl.set_text(ALBUM)
    ctl.check_now()
    qtbot.waitUntil(lambda: status(ctl) is PreviewStatus.ERROR)
    assert ctl.state.message == message
    assert expired == ([True] if isinstance(error, AuthError) else [])


def test_stale_answer_dropped(ctl: LinkPreview, yandex: FakeYandex, qtbot) -> None:
    release = threading.Event()
    yandex.hold["20353"] = release
    ctl.set_text(ALBUM)
    ctl.check_now()
    ctl.set_text(ALBUM2)
    ctl.check_now()
    qtbot.waitUntil(lambda: status(ctl) is PreviewStatus.READY)
    release.set()
    qtbot.waitUntil(lambda: len(yandex.calls) == 2)
    qtbot.wait(50)
    assert ctl.state.target.id == "777"


def test_cover_small_and_cached(ctl: LinkPreview, yandex: FakeYandex, qtbot) -> None:
    got: list[str] = []
    ctl.cover_loaded.connect(lambda url, data: got.append(url))
    ctl.set_text(ALBUM)
    ctl.check_now()
    qtbot.waitUntil(lambda: got == [COVER])
    assert yandex.covers == ["https://avatars.yandex.net/get-music-content/a/200x200"]
    ctl.check_now()
    qtbot.waitUntil(lambda: len(got) == 2)
    assert len(yandex.covers) == 1  # второй раз из памяти


# --- подписи ------------------------------------------------------------------------


def test_plural() -> None:
    forms = ("трек", "трека", "треков")
    got = [plural(n, forms) for n in (1, 2, 5, 11, 12, 21, 22, 25, 101, 111)]
    assert got == [
        "1 трек", "2 трека", "5 треков", "11 треков", "12 треков",
        "21 трек", "22 трека", "25 треков", "101 трек", "111 треков",
    ]  # fmt: skip


def test_describe_by_kind() -> None:
    album = Target(TargetKind.ALBUM, "1")
    assert describe(info(album)) == "The White Stripes · 2003 · 15 треков"
    assert describe(info(album, year=None, subtitle=None)) == "15 треков"
    track = Target(TargetKind.TRACK, "2")
    assert describe(info(track, album_title="Elephant")) == "The White Stripes · Elephant · 2003"
    artist = Target(TargetKind.ARTIST, "3")
    assert describe(info(artist, album_count=12, track_count=None)) == "Исполнитель · 12 альбомов"
    playlist = Target(TargetKind.PLAYLIST, "lk.x")
    assert describe(info(playlist, subtitle="Дмитрий", year=None, track_count=1)) == (
        "Дмитрий · 1 трек"
    )


# --- окно ---------------------------------------------------------------------------


def make_window(qtbot, tmp_path: Path, fake: FakeAuth, yandex: FakeYandex):
    preview_runner = TaskRunner()
    ctl = LinkPreview(preview_runner, yandex.preview, yandex.fetch_cover, delay_ms=10)
    w = MainWindow(Settings(folder=str(tmp_path)), tmp_path / "s.json", fake.backend(), ctl)
    qtbot.addWidget(w)
    w.opened: list[str] = []
    w.open_url = w.opened.append
    w.show()
    return w


def test_window_shows_preview_and_opens_page(qtbot, tmp_path, yandex) -> None:
    w = make_window(qtbot, tmp_path, FakeAuth(token="good"), yandex)
    qtbot.waitUntil(lambda: w.session is not None)
    w.link_edit.setText(ALBUM)
    qtbot.waitUntil(lambda: w.source_title.text() == "Альбом 20353")
    assert w.source_subtitle.text() == "The White Stripes · 2003 · 15 треков"
    assert not w.link_message.isVisible()
    qtbot.waitUntil(lambda: not w.cover.pixmap().isNull())
    qtbot.mouseClick(w.cover, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(w.source_title, Qt.MouseButton.LeftButton)
    assert w.opened == [ALBUM, ALBUM]

    w.link_edit.clear()  # крестик в поле
    assert w.source_title.text() == EMPTY_TITLE and w.cover.pixmap().isNull()
    qtbot.mouseClick(w.cover, Qt.MouseButton.LeftButton)
    assert w.opened == [ALBUM, ALBUM]  # без предпросмотра клик ничего не открывает


def test_window_invalid_link_marks_field(qtbot, tmp_path, yandex) -> None:
    w = make_window(qtbot, tmp_path, FakeAuth(token="good"), yandex)
    w.link_edit.setText("привет")
    qtbot.waitUntil(w.link_message.isVisible)
    assert w.link_message.text() == INVALID_LINK
    assert w.link_message.property("tone") == "error" and w.link_edit.property("error") is True
    w.link_edit.setText(ALBUM)
    qtbot.waitUntil(lambda: w.link_edit.property("error") is False)


def test_window_without_login_asks_to_log_in(qtbot, tmp_path, yandex) -> None:
    fake = FakeAuth()
    w = make_window(qtbot, tmp_path, fake, yandex)
    w.link_edit.setText(ALBUM)
    qtbot.waitUntil(w.link_message.isVisible)
    assert w.link_message.text() == NEED_LOGIN and w.link_message.property("tone") == "hint"
    assert w.link_edit.property("error") is False and yandex.calls == []
    w.show_login()
    fake.confirm()
    qtbot.waitUntil(lambda: w.source_title.text() == "Альбом 20353")


def test_window_auth_expired_logs_out(qtbot, tmp_path, yandex) -> None:
    fake = FakeAuth(token="good")
    w = make_window(qtbot, tmp_path, fake, yandex)
    qtbot.waitUntil(lambda: w.session is not None)
    yandex.errors["20353"] = AuthError("x")
    w.link_edit.setText(ALBUM)
    qtbot.waitUntil(lambda: w.account_button.text() == "Войти")
    assert w.session is None and fake.store.load() is None
    assert "устарел" in w.account_note.text()
    assert w.preview.client is None
