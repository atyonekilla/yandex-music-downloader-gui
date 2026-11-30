"""Пиксельный барсук, облачко состояния и значок программы.

Перенос утверждённого прототипа ``docs/design/badger.html`` один в один:
:func:`build` — та же функция позы, :data:`FRAMES` — те же кадры и скорости.
Совпадение с прототипом по пикселям проверяет ``tests/test_gui_badger.py``
(эталонные кадры сняты из прототипа в ``tests/data/badger_frames.json``).

* :class:`BadgerProgress` — полоса прогресса, по которой бежит барсук;
* :func:`app_icon` — значок программы (морда 16×16 на тёмном фоне).
"""

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget

W, H, GROUND = 48, 28, 23

PALETTE = {
    "K": "#1C1B1A", "D": "#3A3936", "G": "#6E6D67", "g": "#8F8D86", "L": "#B8B6AE",
    "l": "#D6D4CC", "W": "#F4F2EC", "E": "#FFFFFF", "c": "#C9C6BC", "Y": "#EF9F27",
    "B": "#4A9BEA", "Z": "#9C9A93", "P": "#378ADD", "A": "#3B9A2A", "I": "#FFFFFF",
}  # fmt: skip
SHADOW = QColor(0, 0, 0, 41)

Grid = list[list[str]]


class BadgerState(StrEnum):
    RUN = "run"  # идёт загрузка
    SIT = "sit"  # пауза или отмена
    HAPPY = "happy"  # всё скачано
    SAD = "sad"  # есть ошибки


class BubbleMode(StrEnum):
    ICON = "icon"
    TEXT = "text"
    BOTH = "both"


def jround(value: float) -> int:
    """Округление как ``Math.round`` в JavaScript (половина — вверх)."""
    return math.floor(value + 0.5)


def _blank() -> Grid:
    return [["."] * W for _ in range(H)]


def build(
    *,
    phase: int = 0,
    tail: int = 0,
    head_drop: int = 0,
    sit: bool = False,
    happy: bool = False,
    blink: bool = False,
    tuck: bool = False,
    tear: int | None = None,
) -> Grid:
    """Барсук в сетке 48×28. Повторяет ``build(o)`` из прототипа."""
    g = _blank()

    def put(x: float, y: float, c: str) -> None:
        xi, yi = jround(x), jround(y)
        if 0 <= xi < W and 0 <= yi < H:
            g[yi][xi] = c

    # хвост
    for i in range(5):
        x = 6 - i
        y0 = 12 - tail * (i // 2) + math.floor(i * 0.6)
        put(x, y0, "l" if i > 2 else "L")
        put(x, y0 + 1, "g")
        if i < 3:
            put(x, y0 + 2, "G")

    # тело: низкое, длинное, седая шерсть
    for x in range(6, 32):
        t = (x - 18) / 13
        top = jround(8.8 + 2.4 * t * t)
        bot = 17 - (jround((10 - x) * 0.8) if x < 10 else 0)
        for y in range(top, bot + 1):
            if y == top:
                c = "L" if x % 3 == 0 else "D"
            elif y == top + 1:
                c = "l" if x % 2 == 0 else "L"
            elif y == top + 2:
                c = "g" if (x + y) % 3 == 0 else "L"
            elif y >= bot - 1:
                c = "K" if y == bot else "D"
            elif (x * 5 + y * 3) % 7 == 0:
                c = "l"
            elif (x + 2 * y) % 4 == 0:
                c = "G"
            else:
                c = "g"
            if x == 6 or (x == 7 and y > top + 1):
                c = "D" if y <= top + 1 else ("g" if c == "l" else c)
            put(x, y, c)

    # голова: клин, белая полоса сверху, чёрная через глаз, белая щека, чёрное горло
    def top_h(x: float) -> float:
        return 5.2 + (x - 27) * 0.44 + head_drop

    def bot_h(x: float) -> float:
        return 18.6 - (x - 27) * 0.17 + head_drop

    for x in range(27, 47):
        tp, bt = jround(top_h(x)), jround(bot_h(x))
        for y in range(tp, bt + 1):
            rel = y - tp
            if rel <= 1:
                c = "l" if (rel == 0 and x < 31) else "W"
            elif rel <= 5 + (1 if x < 34 else 0) - (1 if x > 42 else 0):
                c = "D" if (x < 29 and rel == 2) else "K"
            elif y >= bt - 1 and x < 35:
                c = "K" if y == bt else "D"
            else:
                c = "l" if (x > 43 and y == bt) else "W"
            put(x, y, c)

    ex, ey = 38, jround(top_h(38)) + 3
    if happy:
        put(ex - 1, ey + 1, "W")
        put(ex, ey, "W")
        put(ex + 1, ey, "W")
        put(ex + 2, ey + 1, "W")
    elif not blink:
        put(ex, ey, "E")
        put(ex + 1, ey, "E")
        put(ex, ey + 1, "l")
        put(ex + 1, ey + 1, "D")

    # ухо
    ey0 = jround(top_h(31)) - 3
    put(30, ey0, "W")
    put(31, ey0, "W")
    put(32, ey0, "l")
    for x in (29, 30, 31, 32):
        put(x, ey0 + 1, "K")
    put(33, ey0 + 1, "D")
    for x in (30, 31, 32):
        put(x, ey0 + 2, "K")

    # нос
    ny = jround(top_h(46)) + 1
    for y in range(ny - 1, ny + 2):
        put(46, y, "K")
        put(47, y, "K")
    put(47, ny - 1, "G")
    put(46, ny + 2, "D")
    put(45, ny - 2, "l")

    if tear is not None:
        put(ex, ey + 3 + tear, "B")

    if sit:
        out = _blank()
        for y in range(H):
            for x in range(W):
                if g[y][x] == ".":
                    continue
                n2 = y - jround(max(0, x - 12) * 0.28) + 4
                if 0 <= n2 < H:
                    out[n2][x] = g[y][x]
        g[:] = out
        for lx in (26, 30):
            top_y = 17 - jround((lx + 1 - 12) * 0.28) + 4 - 1
            for y in range(top_y, GROUND):
                put(lx, y, "D" if y < top_y + 2 else "K")
                put(lx + 1, y, "K")
                put(lx + 2, y, "D" if y < top_y + 2 else "K")
            put(lx + 3, GROUND - 1, "c")
        for x in range(7, 15):
            put(x, GROUND - 1, "K")
            put(x, GROUND - 2, "D" if x < 9 else "K")
        put(15, GROUND - 1, "c")
    else:
        legs = [(9, "A"), (14, "B"), (24, "B"), (28, "A")]
        dx_a, dx_b = [-2, 0, 2, 0][phase], [2, 0, -2, 0][phase]
        lift_a, lift_b = [0, 1, 0, 0][phase], [0, 0, 0, 1][phase]
        for lx, grp in legs:
            dx = 0 if tuck else (dx_a if grp == "A" else dx_b)
            lift = 2 if tuck else (lift_a if grp == "A" else lift_b)
            y0, y1 = 16, GROUND - 1 - lift
            for y in range(y0, y1 + 1):
                s = jround(dx * (y - y0) / ((y1 - y0) or 1))
                put(lx + s, y, "D" if y < 18 else "K")
                put(lx + 1 + s, y, "K")
                put(lx + 2 + s, y, "D" if y < 18 else "G")
            put(lx + 3 + dx, y1, "c")
            put(lx + dx, y1, "K")
    return g


def _add_stars(g: Grid, first: bool) -> None:
    def star(x: int, y: int) -> None:
        for p, q in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)):
            xx, yy = x + p, y + q
            if 0 <= xx < W and 0 <= yy < H and g[yy][xx] == ".":
                g[yy][xx] = "Y"

    if first:
        star(4, 3)
        star(20, 1)
    else:
        star(9, 1)
        star(24, 4)


def _add_z(g: Grid, k: int) -> None:
    x, y = 18 + k // 2, 3 - k // 3
    for a, b in ((0, 0), (1, 0), (2, 0), (1, 1), (0, 2), (1, 2), (2, 2)):
        xx, yy = x + a, y + b
        if yy >= 0 and xx < W and g[yy][xx] == ".":
            g[yy][xx] = "Z"


def _shadow(g: Grid) -> None:
    for x in range(7, 37):
        if g[GROUND][x] == ".":
            g[GROUND][x] = "S"


@dataclass(frozen=True)
class Frame:
    grid: Grid
    dy: int  # сдвиг барсука по вертикали (тень остаётся на земле)


def _frame(grid: Grid, dy: int) -> Frame:
    _shadow(grid)
    return Frame(grid, dy)


def _run_frames() -> list[Frame]:
    return [_frame(build(phase=p, tail=p % 2), -1 if p % 2 == 1 else 0) for p in range(4)]


def _sit_frames() -> list[Frame]:
    frames = []
    for i in range(18):
        g = build(sit=True, blink=i in (9, 10))
        if i < 12:
            _add_z(g, i % 6)
        frames.append(_frame(g, 0))
    return frames


def _happy_frames() -> list[Frame]:
    frames = []
    for i, d in enumerate([0, -2, -4, -5, -5, -4, -2, 0, 0]):
        g = build(happy=True, tuck=d < 0, tail=i % 2)
        _add_stars(g, i % 2 == 0)
        frames.append(_frame(g, d))
    return frames


def _sad_frames() -> list[Frame]:
    return [_frame(build(head_drop=2, tear=i if i < 5 else None, tail=-1), 0) for i in range(8)]


FRAMES: dict[BadgerState, list[Frame]] = {
    BadgerState.RUN: _run_frames(),
    BadgerState.SIT: _sit_frames(),
    BadgerState.HAPPY: _happy_frames(),
    BadgerState.SAD: _sad_frames(),
}
FRAME_MS: dict[BadgerState, int] = {
    BadgerState.RUN: 120,
    BadgerState.SIT: 230,
    BadgerState.HAPPY: 95,
    BadgerState.SAD: 240,
}

# --- облачко ----------------------------------------------------------------------

BUBBLE_ICONS: dict[BadgerState, list[str]] = {
    BadgerState.SIT: ["........", ".PP..PP.", ".PP..PP.", ".PP..PP.",
                      ".PP..PP.", ".PP..PP.", ".PP..PP.", "........"],
    BadgerState.SAD: ["...YY...", "..YYYY..", "..YKKY..", ".YYKKYY.",
                      ".YYKKYY.", "YYYYYYYY", "YYYKKYYY", "YYYYYYYY"],
    BadgerState.HAPPY: ["........", ".......A", "......AA", ".A...AA.",
                        ".AA.AA..", "..AAA...", "...A....", "........"],
}  # fmt: skip
BUBBLE_TEXT_COLORS = {
    BadgerState.SIT: "#185FA5",
    BadgerState.SAD: "#854F0B",
    BadgerState.HAPPY: "#3B6D11",
}
BUBBLE_H = 12  # высота облачка в клетках, плюс 2 клетки хвостика
POP_MS = 280


def bubble_text(state: BadgerState, errors: int = 0) -> str:
    return {
        BadgerState.SIT: "Пауза",
        BadgerState.SAD: f"Ошибки: {errors}",
        BadgerState.HAPPY: "Готово!",
    }.get(state, "")


# --- значок -----------------------------------------------------------------------

FACE = [
    "................", "..LL........LL..", ".LKKL.LWWL.LKKL.", ".LKKKLWWWWLKKKL.",
    ".LKKKKWWWWKKKKL.", "LWKKKKWWWWKKKKWL", "LWWKKKWWWWKKKWWL", "LWWKKKWWWWKKKWWL",
    "LWWKIKKWWKKIKWWL", "LWWKKKKWWKKKKWWL", ".LWWKKKWWKKKWWL.", ".LWWWKKWWKKWWWL.",
    "..LWWWKWWKWWWL..", "...LWWWWWWWWL...", "....LWKKKKWL....", ".....LKKKKL.....",
]  # fmt: skip
ICON_BG = "#2C2C2A"
ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def face_pixmap(size: int) -> QPixmap:
    """Значок нужного размера. 16 px — морда ровно в сетке, без полей."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    if size < 20:
        scale, pad = size / 16, 0.0
        p.fillRect(0, 0, size, size, QColor(ICON_BG))
    else:
        scale = size // 20
        pad = (size - 20 * scale) / 2 + 2 * scale
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setBrush(QColor(ICON_BG))
        p.setPen(Qt.PenStyle.NoPen)
        origin = (size - 20 * scale) / 2
        p.drawRoundedRect(QRectF(origin, origin, 20 * scale, 20 * scale), 3 * scale, 3 * scale)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    for y, row in enumerate(FACE):
        for x, ch in enumerate(row):
            if ch != ".":
                p.fillRect(
                    QRectF(pad + x * scale, pad + y * scale, scale, scale), QColor(PALETTE[ch])
                )
    p.end()
    return pm


def app_icon() -> QIcon:
    icon = QIcon()
    for size in ICON_SIZES:
        icon.addPixmap(face_pixmap(size))
    return icon


# --- отрисовка --------------------------------------------------------------------

_COLORS = {k: QColor(v) for k, v in PALETTE.items()}
# Обводка по контуру: без неё белая морда сливается со светлым фоном окна.
OUTLINE = QColor("#2C2C2A")
_outline_cache: dict[int, list[tuple[int, int]]] = {}


def outline_cells(frame: Frame) -> list[tuple[int, int]]:
    """Пустые клетки, соседние с барсуком (по 4 направлениям). Могут выходить за сетку."""
    key = id(frame)
    if key not in _outline_cache:
        filled = {
            (x, y)
            for y, row in enumerate(frame.grid)
            for x, ch in enumerate(row)
            if ch not in (".", "S")
        }
        cells = set()
        for x, y in filled:
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if (nx, ny) not in filled:
                    cells.add((nx, ny))
        _outline_cache[key] = sorted(cells)
    return _outline_cache[key]


def paint_frame(
    p: QPainter,
    frame: Frame,
    x0: float,
    y0: float,
    cell: float,
    outline: QColor | None = OUTLINE,
) -> None:
    if outline is not None:
        for x, y in outline_cells(frame):
            p.fillRect(
                QRectF(x0 + x * cell, y0 + (y + frame.dy) * cell, cell + 0.05, cell + 0.05),
                outline,
            )
    for y, row in enumerate(frame.grid):
        for x, ch in enumerate(row):
            if ch == ".":
                continue
            color = SHADOW if ch == "S" else _COLORS[ch]
            yy = y if ch == "S" else y + frame.dy
            p.fillRect(QRectF(x0 + x * cell, y0 + yy * cell, cell + 0.05, cell + 0.05), color)


def bubble_size(state: BadgerState, mode: BubbleMode, text: str, font: QFont, cell: float) -> int:
    """Ширина облачка в клетках."""
    show_icon = mode is not BubbleMode.TEXT
    show_text = mode is not BubbleMode.ICON and bool(text)
    text_cells = math.ceil(QFontMetricsF(font).horizontalAdvance(text) / cell) if show_text else 0
    return 3 + (8 if show_icon else 0) + (2 if show_icon and show_text else 0) + text_cells + 3


def paint_bubble(
    p: QPainter,
    state: BadgerState,
    mode: BubbleMode,
    text: str,
    x0: float,
    y0: float,
    cell: float,
    font: QFont,
) -> None:
    """Пиксельное облачко: белое, с чёрной обводкой и хвостиком вниз слева."""
    w, h = bubble_size(state, mode, text, font, cell), BUBBLE_H
    black, white = _COLORS["K"], _COLORS["W"]

    def r(x: float, y: float, color: QColor) -> None:
        p.fillRect(QRectF(x0 + x * cell, y0 + y * cell, cell + 0.05, cell + 0.05), color)

    for x in range(1, w - 1):
        r(x, 0, black)
        r(x, h - 1, black)
    for y in range(1, h - 1):
        r(0, y, black)
        r(w - 1, y, black)
    p.fillRect(QRectF(x0 + cell, y0 + cell, (w - 2) * cell, (h - 2) * cell), white)
    tx = 4
    r(tx, h - 1, white)
    r(tx + 1, h - 1, white)
    r(tx - 1, h, black)
    r(tx, h, white)
    r(tx + 1, h, black)
    r(tx, h + 1, black)

    cx = 3
    show_icon = mode is not BubbleMode.TEXT
    show_text = mode is not BubbleMode.ICON and bool(text)
    if show_icon:
        for y, row in enumerate(BUBBLE_ICONS[state]):
            for x, ch in enumerate(row):
                if ch != ".":
                    r(cx + x, 2 + y, _COLORS[ch])
        cx += 8 + (2 if show_text else 0)
    if show_text:
        p.setPen(QColor(BUBBLE_TEXT_COLORS[state]))
        p.setFont(font)
        p.drawText(
            QRectF(x0 + cx * cell, y0 + cell, w * cell, (h - 2) * cell),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            text,
        )


class BadgerAnimator:
    """Состояние и текущий кадр барсука. Время передаётся снаружи — удобно тестировать."""

    def __init__(self, now: Callable[[], float] = time.monotonic) -> None:
        self._now = now
        self.state = BadgerState.RUN
        self.index = 0
        self._last = now()
        self._acc = 0.0
        self.bubble_since = now()

    def set_state(self, state: BadgerState) -> bool:
        state = BadgerState(state)
        if state is self.state:
            return False
        self.state, self.index, self._acc = state, 0, 0.0
        self.bubble_since = self._now()
        return True

    def tick(self) -> bool:
        """Продвигает анимацию. ``True`` — кадр сменился."""
        now = self._now()
        self._acc += min(0.1, now - self._last) * 1000
        self._last = now
        step = FRAME_MS[self.state]
        if self._acc + 1e-6 < step:  # допуск на округление дробей времени
            return False
        self._acc -= step
        self.index = (self.index + 1) % len(FRAMES[self.state])
        return True

    @property
    def frame(self) -> Frame:
        return FRAMES[self.state][self.index]

    def bubble_scale(self) -> float:
        """Масштаб облачка: «выпрыгивание» в первые 280 мс, потом 1."""
        t = (self._now() - self.bubble_since) * 1000 / POP_MS
        if t >= 1:
            return 1.0
        # пружинка: чуть больше 1 в конце, как cubic-bezier(.3,1.6,.5,1)
        return max(0.2, 1 - (1 - t) ** 3 + math.sin(t * math.pi) * 0.18)

    def bubble_float(self) -> float:
        """Покачивание облачка, в клетках (0…-1.5), период 1.6 с."""
        t = self._now() - self.bubble_since
        return -0.75 * (1 - math.cos(t * 2 * math.pi / 1.6))


class BadgerProgress(QWidget):
    """Полоса прогресса, по которой бежит барсук. Над головой — облачко состояния."""

    CELL = 3  # пикселей на клетку на полосе загрузки (барсук 144×84 px)
    BAR_H = 6

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.anim = BadgerAnimator()
        self._value = 0.0
        self._errors = 0
        self._mode = BubbleMode.ICON
        self._track = QColor("#F1EFE8")
        self._fill = QColor("#378ADD")
        self._outline = QColor(OUTLINE)
        self._font = QFont()
        self._font.setPixelSize(11)
        self._font.setBold(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(self.sizeHint().height())
        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._on_tick)
        self._timer.start()

    # --- управление ---------------------------------------------------------------

    def set_value(self, fraction: float) -> None:
        self._value = min(1.0, max(0.0, fraction))
        self.update()

    def value(self) -> float:
        return self._value

    def set_state(self, state: BadgerState, errors: int = 0) -> None:
        self._errors = errors
        self.anim.set_state(state)
        self.update()

    def state(self) -> BadgerState:
        return self.anim.state

    def set_bubble_mode(self, mode: BubbleMode | str) -> None:
        self._mode = BubbleMode(mode)
        self.update()

    def set_colors(self, track: str, fill: str, outline: str | None = None) -> None:
        self._track, self._fill = QColor(track), QColor(fill)
        if outline is not None:
            self._outline = QColor(outline)
        self.update()

    # --- Qt -----------------------------------------------------------------------

    def sizeHint(self) -> QSize:
        # Сверху у барсука пустые ряды (над ухом), облачко заходит на них.
        cell = self.CELL
        return QSize(400, int((GROUND - 3 + BUBBLE_H + 2) * cell + self.BAR_H))

    def _on_tick(self) -> None:
        changed = self.anim.tick()
        if changed or self.anim.state is not BadgerState.RUN:
            self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 — имя метода Qt
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        cell = self.CELL
        sprite_w = W * cell
        margin = sprite_w * 0.85  # барсук не вылезает за края на 0 % и 100 %
        bar_y = self.height() - self.BAR_H
        bar_left, bar_right = 0, self.width()

        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._track)
        p.drawRoundedRect(QRectF(bar_left, bar_y, bar_right, self.BAR_H), 3, 3)
        if self._value > 0:
            p.setBrush(self._fill)
            p.drawRoundedRect(QRectF(bar_left, bar_y, bar_right * self._value, self.BAR_H), 3, 3)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        # Нос барсука — на краю заполненной части.
        nose_x = bar_left + (bar_right - bar_left) * self._value
        x0 = max(0.0, min(self.width() - sprite_w, nose_x - margin))
        y0 = bar_y - (GROUND + 1) * cell + 3 * cell
        paint_frame(p, self.anim.frame, x0, y0, cell, self._outline)

        if self.anim.state is not BadgerState.RUN:
            text = bubble_text(self.anim.state, self._errors)
            scale = self.anim.bubble_scale()
            bx = x0 + 29 * cell
            by = y0 - (BUBBLE_H + 2) * cell + 6 * cell + self.anim.bubble_float() * cell
            w = bubble_size(self.anim.state, self._mode, text, self._font, cell)
            if bx + w * cell > self.width():
                bx = self.width() - w * cell
            p.save()
            # Масштаб вокруг хвостика облачка.
            pivot_x, pivot_y = bx + 4 * cell, by + (BUBBLE_H + 2) * cell
            p.translate(pivot_x, pivot_y)
            p.scale(scale, scale)
            p.translate(-pivot_x, -pivot_y)
            paint_bubble(p, self.anim.state, self._mode, text, bx, by, cell, self._font)
            p.restore()
        p.end()
