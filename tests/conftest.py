import os

# Тесты окна работают без экрана. Шрифты Windows — чтобы текст не был квадратиками
# на снимках (на сами проверки не влияет).
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
