"""Барсук в Qt совпадает с утверждённым прототипом docs/design/badger.html по пикселям."""

import json
from pathlib import Path

import pytest
from PySide6.QtGui import QColor, QFont, QImage, QPainter

from yandex_music_downloader_ui.gui.badger import (
    BUBBLE_ICONS,
    FACE,
    FRAME_MS,
    FRAMES,
    GROUND,
    BadgerAnimator,
    BadgerProgress,
    BadgerState,
    BubbleMode,
    app_icon,
    bubble_size,
    bubble_text,
    face_pixmap,
    jround,
    outline_cells,
    paint_frame,
)

GOLDEN = json.loads((Path(__file__).parent / "data" / "badger_golden.json").read_text("utf-8"))


def fnv(text: str) -> str:
    h = 0x811C9DC5
    for ch in text:
        h ^= ord(ch)
        h = (h * 0x01000193) & 0xFFFFFFFF
    return f"{h:08x}"


@pytest.mark.parametrize("state", list(BadgerState))
def test_frames_match_prototype(state: BadgerState) -> None:
    mine = [fnv(f"{f.dy}|" + "\n".join("".join(r) for r in f.grid)) for f in FRAMES[state]]
    assert mine == GOLDEN["frames"][state.value]


def test_speeds_and_face_match_prototype() -> None:
    assert {k.value: v for k, v in FRAME_MS.items()} == GOLDEN["speed"]
    assert fnv("\n".join(FACE)) == GOLDEN["face"]


def test_jround_like_javascript() -> None:
    assert [jround(v) for v in (0.5, 1.5, 2.5, -0.5, -1.5, 2.4999)] == [1, 2, 3, 0, -1, 2]


def test_states_look_different() -> None:
    first = {s: FRAMES[s][0].grid for s in BadgerState}
    assert len({json.dumps(g) for g in first.values()}) == 4
    # бег — разные кадры лап
    assert len({json.dumps(f.grid) for f in FRAMES[BadgerState.RUN]}) == 4


def test_state_details() -> None:
    cells = lambda st, ch: sum(row.count(ch) for f in FRAMES[st] for row in f.grid)  # noqa: E731
    assert cells(BadgerState.SAD, "B") > 0  # слеза
    assert cells(BadgerState.HAPPY, "Y") > 0  # звёздочки
    assert cells(BadgerState.SIT, "Z") > 0  # дремлет
    assert min(f.dy for f in FRAMES[BadgerState.HAPPY]) == -5  # прыгает
    # моргание: в двух кадрах сидения нет блика глаза
    assert sum(1 for f in FRAMES[BadgerState.SIT] if not any("E" in r for r in f.grid)) == 2


def test_shadow_on_ground_in_every_frame() -> None:
    for frames in FRAMES.values():
        for f in frames:
            assert "S" in f.grid[GROUND]


def test_outline_surrounds_sprite_without_changing_frame() -> None:
    frame = FRAMES[BadgerState.RUN][0]
    before = json.dumps(frame.grid)
    cells = outline_cells(frame)
    assert cells and json.dumps(frame.grid) == before
    for x, y in cells:
        inside = 0 <= y < len(frame.grid) and 0 <= x < len(frame.grid[0])
        assert not inside or frame.grid[y][x] in (".", "S")


def test_paint_frame_draws_pixels(qapp) -> None:
    img = QImage(48 * 4, 30 * 4, QImage.Format.Format_ARGB32)
    img.fill(QColor("#FAF9F5"))
    p = QPainter(img)
    paint_frame(p, FRAMES[BadgerState.RUN][0], 0, 4, 4)
    p.end()
    # нос барсука — чёрный пиксель на правом краю головы
    colors = {
        img.pixelColor(x, y).name()
        for x in range(0, img.width(), 4)
        for y in range(0, img.height(), 4)
    }
    assert "#1c1b1a" in colors and "#f4f2ec" in colors


def test_icon_sizes(qapp) -> None:
    icon = app_icon()
    sizes = {(s.width(), s.height()) for s in icon.availableSizes()}
    for size in (16, 32, 48, 256):
        assert (size, size) in sizes
    pm16 = face_pixmap(16).toImage()
    assert pm16.pixelColor(0, 0).name() == "#2c2c2a"  # фон без полей
    assert pm16.pixelColor(4, 8).name() == "#ffffff"  # блик глаза (I)


def test_bubble_content() -> None:
    assert set(BUBBLE_ICONS) == {BadgerState.SIT, BadgerState.SAD, BadgerState.HAPPY}
    assert bubble_text(BadgerState.SAD, 3) == "Ошибки: 3"
    assert bubble_text(BadgerState.HAPPY) == "Готово!"
    assert bubble_text(BadgerState.RUN) == ""


def test_bubble_width_by_mode(qapp) -> None:
    font = QFont()
    font.setPixelSize(11)
    icon = bubble_size(BadgerState.SIT, BubbleMode.ICON, "Пауза", font, 3)
    text = bubble_size(BadgerState.SIT, BubbleMode.TEXT, "Пауза", font, 3)
    both = bubble_size(BadgerState.SIT, BubbleMode.BOTH, "Пауза", font, 3)
    assert icon == 14 and text > 6 and both > max(icon, text)


class FakeClock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


def test_animator_frames_and_states() -> None:
    clock = FakeClock()
    anim = BadgerAnimator(now=clock)
    assert anim.state is BadgerState.RUN and anim.index == 0
    clock.t += 0.05
    assert not anim.tick()  # 50 мс < 120 мс на кадр бега
    clock.t += 0.07
    assert anim.tick() and anim.index == 1  # 120 мс — следующий кадр
    changes = 0
    for _ in range(9):  # ещё 9 × 40 мс = 360 мс = 3 кадра
        clock.t += 0.04
        changes += anim.tick()
    assert changes == 3 and anim.index == 0  # 4 кадра по кругу
    clock.t += 5  # «зависание» не прокручивает много кадров разом
    anim.tick()
    assert anim.index in (0, 1)

    assert anim.set_state(BadgerState.SAD) and anim.index == 0
    assert not anim.set_state(BadgerState.SAD)  # повтор не сбрасывает
    assert anim.bubble_scale() < 1  # облачко только выпрыгивает
    clock.t += 1
    assert anim.bubble_scale() == 1.0
    assert -1.5 <= anim.bubble_float() <= 0


def test_progress_widget(qtbot) -> None:
    widget = BadgerProgress()
    qtbot.addWidget(widget)
    widget.resize(600, widget.sizeHint().height())
    widget.set_value(1.5)
    assert widget.value() == 1.0
    widget.set_value(-1)
    assert widget.value() == 0.0
    widget.set_state(BadgerState.SAD, errors=2)
    widget.set_bubble_mode("both")
    widget.set_colors("#30302E", "#378ADD", "#8F8D86")
    assert widget.state() is BadgerState.SAD
    image = widget.grab().toImage()  # отрисовка не падает
    assert image.width() == 600
