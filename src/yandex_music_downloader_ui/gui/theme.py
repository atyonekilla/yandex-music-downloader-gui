"""Тема окна: светлая или тёмная, как в Windows, и цвета кнопок по смыслу.

Роль кнопки задаётся свойством ``role``::

    button.setProperty("role", "primary")   # «Скачать» — синяя, одна на окно
    button.setProperty("role", "danger")    # «Отмена» — красная
    button.setProperty("role", "warning")   # «Повторить ошибки» — жёлтая
    (без роли)                              # нейтральная: «Обзор», ⚙

При наведении кнопка заливается своим цветом и получает рамку-«свечение»
(в QSS нет box-shadow, поэтому свечение — это толстая рамка светлого оттенка).
"""

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication


@dataclass(frozen=True)
class Colors:
    window: str
    panel: str
    field: str
    text: str
    text2: str
    muted: str
    border: str
    border_strong: str
    neutral_bg: str
    accent: str
    accent_hover: str
    accent_bg: str
    accent_text: str
    on_accent: str
    danger: str
    danger_bg: str
    danger_text: str
    danger_border: str
    warning: str
    warning_bg: str
    warning_text: str
    warning_border: str
    on_warning: str
    success_bg: str
    success_text: str
    badger_outline: str


LIGHT = Colors(
    window="#FAF9F5", panel="#FFFFFF", field="#FFFFFF", text="#1C1B1A", text2="#5F5E5A",
    muted="#888780", border="#E3E1DA", border_strong="#C9C6BC", neutral_bg="#F1EFE8",
    accent="#378ADD", accent_hover="#185FA5", accent_bg="#E6F1FB", accent_text="#185FA5",
    on_accent="#FFFFFF", danger="#E24B4A", danger_bg="#FCEBEB", danger_text="#A32D2D",
    danger_border="#F09595", warning="#EF9F27", warning_bg="#FAEEDA", warning_text="#854F0B",
    warning_border="#FAC775", on_warning="#1C1B1A", success_bg="#EAF3DE",
    success_text="#3B6D11", badger_outline="#2C2C2A",
)  # fmt: skip

DARK = Colors(
    window="#1F1E1D", panel="#262624", field="#2C2C2A", text="#F4F2EC", text2="#B4B2A9",
    muted="#888780", border="#3A3936", border_strong="#55544F", neutral_bg="#30302E",
    accent="#378ADD", accent_hover="#5A9FE3", accent_bg="#0C447C", accent_text="#B5D4F4",
    on_accent="#FFFFFF", danger="#E24B4A", danger_bg="#501313", danger_text="#F7C1C1",
    danger_border="#A32D2D", warning="#EF9F27", warning_bg="#412402", warning_text="#FAC775",
    warning_border="#854F0B", on_warning="#1C1B1A", success_bg="#173404",
    success_text="#C0DD97", badger_outline="#8F8D86",
)  # fmt: skip


def is_dark() -> bool:
    hints = QGuiApplication.styleHints()
    return hints.colorScheme() == Qt.ColorScheme.Dark


def current_colors() -> Colors:
    return DARK if is_dark() else LIGHT


def build_qss(c: Colors) -> str:
    return f"""
QWidget {{ color: {c.text}; font-family: "Segoe UI", "Inter", sans-serif; font-size: 10pt; }}
QTabBar {{ qproperty-drawBase: 0; }}
QMainWindow, QDialog, #central {{ background: {c.window}; }}
#header {{ background: {c.panel}; border-bottom: 1px solid {c.border}; }}
#appTitle {{ font-size: 13pt; font-weight: 600; }}
#muted, QLabel[muted="true"] {{ color: {c.text2}; }}
#sourceTitle {{ font-size: 12pt; font-weight: 600; }}
#cover {{ background: {c.neutral_bg}; border-radius: 8px; color: {c.muted}; }}
#accountNote {{
    background: {c.warning_bg}; color: {c.warning_text}; border: 1px solid {c.warning_border};
    border-radius: 10px; padding: 2px 10px; font-size: 9pt;
}}
#loginCode {{
    font-family: "Consolas", "Cascadia Mono", monospace; font-size: 26pt; font-weight: 600;
    letter-spacing: 4px; padding: 10px; background: {c.neutral_bg}; border-radius: 8px;
}}
#loginError, #linkMessage[tone="error"] {{ color: {c.danger_text}; }}
#linkMessage[tone="hint"] {{ color: {c.text2}; }}
QLineEdit[error="true"] {{ border: 1px solid {c.danger}; }}
QLineEdit[error="true"]:focus {{ border: 2px solid {c.danger}; padding: 4px 8px; }}
#linkButton {{ border: none; background: transparent; color: {c.accent_text}; padding: 2px 0; }}
#linkButton:hover {{ text-decoration: underline; background: transparent; }}
#fieldButton {{
    border: none; background: transparent; color: {c.accent_text}; padding: 2px 0 4px 0;
    min-height: 18px; font-family: "Consolas", "Cascadia Mono", monospace;
}}
#fieldButton:hover {{ text-decoration: underline; background: transparent; }}

#sectionTitle {{ font-size: 11pt; font-weight: 600; }}
#templateExample {{ color: {c.text2}; font-family: "Consolas", "Cascadia Mono", monospace; }}
#jobScroll, #jobContainer {{ background: transparent; }}
#jobRow {{ background: {c.panel}; border: 1px solid {c.border}; border-radius: 8px; }}
#jobRow:hover {{ border-color: {c.border_strong}; }}
#jobRow QLabel {{ background: transparent; }}
#jobRow #jobCover {{ background: {c.neutral_bg}; border-radius: 6px; }}
#jobTitle {{ font-weight: 600; }}
#jobProgress {{ font-weight: 600; }}
#jobRow #jobWarning {{ color: {c.warning_text}; font-size: 9pt; }}
#jobRow QPushButton {{ padding: 3px 12px; }}
#jobRow QPushButton[role="primary"] {{ padding: 3px 14px; }}

QLineEdit, QComboBox {{
    background: {c.field}; border: 1px solid {c.border_strong}; border-radius: 6px;
    padding: 5px 9px; selection-background-color: {c.accent}; selection-color: {c.on_accent};
}}
QLineEdit:focus {{ border: 2px solid {c.accent}; padding: 4px 8px; }}
QComboBox:hover {{ background: {c.accent_bg}; border-color: {c.accent}; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox QAbstractItemView {{
    background: {c.panel}; border: 1px solid {c.border_strong};
    selection-background-color: {c.accent_bg}; selection-color: {c.accent_text};
}}

QPushButton {{
    background: {c.panel}; border: 1px solid {c.border_strong}; border-radius: 6px;
    padding: 6px 14px;
}}
QPushButton:hover {{ background: {c.accent_bg}; border-color: {c.accent}; color: {c.accent_text}; }}
QPushButton:pressed {{ padding-top: 7px; padding-bottom: 5px; }}

QPushButton[role="primary"] {{
    background: {c.accent}; color: {c.on_accent}; border: 2px solid {c.accent};
    font-weight: 600; padding: 6px 20px;
}}
QPushButton[role="primary"]:hover {{
    background: {c.accent_hover}; border: 2px solid {c.accent_bg}; color: {c.on_accent};
}}
QPushButton[role="danger"] {{
    background: {c.danger_bg}; color: {c.danger_text}; border: 1px solid {c.danger_border};
}}
QPushButton[role="danger"]:hover {{
    background: {c.danger}; color: #FFFFFF; border: 2px solid {c.danger_bg}; padding: 5px 13px;
}}
QPushButton[role="warning"] {{
    background: {c.warning_bg}; color: {c.warning_text}; border: 1px solid {c.warning_border};
}}
QPushButton[role="warning"]:hover {{
    background: {c.warning}; color: {c.on_warning}; border: 2px solid {c.warning_bg};
    padding: 5px 13px;
}}

QPushButton:disabled, QPushButton[role]:disabled {{
    background: {c.neutral_bg}; color: {c.muted}; border: 1px solid {c.border};
}}
QLineEdit:disabled, QComboBox:disabled {{
    background: {c.neutral_bg}; color: {c.muted}; border-color: {c.border};
}}

QTabWidget::pane {{ border: none; border-top: 1px solid {c.border}; }}
QTabBar::tab {{
    background: transparent; color: {c.text2}; padding: 8px 14px;
    border-bottom: 2px solid transparent;
}}
QTabBar::tab:hover {{ color: {c.accent_text}; border-bottom-color: {c.accent_bg}; }}
QTabBar::tab:selected {{ color: {c.accent_text}; border-bottom-color: {c.accent}; }}

QTableView {{
    background: {c.panel}; border: none; gridline-color: {c.border};
    selection-background-color: {c.accent_bg}; selection-color: {c.text};
}}
QTableView::item {{ border-bottom: 1px solid {c.border}; padding: 4px; }}
QTableView::item:hover {{ background: {c.neutral_bg}; }}
QHeaderView::section {{
    background: {c.panel}; color: {c.text2}; border: none;
    border-bottom: 1px solid {c.border}; padding: 6px;
}}
QMenuBar {{ background: {c.panel}; }}
QMenuBar::item:selected, QMenu::item:selected {{
    background: {c.accent_bg}; color: {c.accent_text};
}}
QMenu {{ background: {c.panel}; border: 1px solid {c.border_strong}; }}
QToolTip {{ background: {c.panel}; color: {c.text}; border: 1px solid {c.border_strong}; }}
"""


def build_palette(c: Colors) -> QPalette:
    p = QPalette()
    roles = {
        QPalette.ColorRole.Window: c.window,
        QPalette.ColorRole.WindowText: c.text,
        QPalette.ColorRole.Base: c.field,
        QPalette.ColorRole.AlternateBase: c.neutral_bg,
        QPalette.ColorRole.Text: c.text,
        QPalette.ColorRole.Button: c.panel,
        QPalette.ColorRole.ButtonText: c.text,
        QPalette.ColorRole.Highlight: c.accent,
        QPalette.ColorRole.HighlightedText: c.on_accent,
        QPalette.ColorRole.ToolTipBase: c.panel,
        QPalette.ColorRole.ToolTipText: c.text,
        QPalette.ColorRole.PlaceholderText: c.muted,
    }
    for role, color in roles.items():
        p.setColor(role, QColor(color))
    return p


def apply_theme(app: QApplication) -> Colors:
    """Применяет тему по текущей схеме Windows. Возвращает выбранные цвета."""
    colors = current_colors()
    app.setStyle("Fusion")
    app.setPalette(build_palette(colors))
    app.setStyleSheet(build_qss(colors))
    return colors


def follow_system_theme(app: QApplication, on_change=None) -> None:
    """Перекрашивает окно, когда в Windows переключают светлую или тёмную тему."""

    def changed(*_args) -> None:
        colors = apply_theme(app)
        if on_change is not None:
            on_change(colors)

    QGuiApplication.styleHints().colorSchemeChanged.connect(changed)
