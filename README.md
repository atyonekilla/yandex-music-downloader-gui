<div align="center">

# 🦡 Yandex Music Downloader

Загрузчик музыки из Яндекс.Музыки с простым окном:
вставили ссылку → выбрали папку → нажали **Скачать**

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Qt](https://img.shields.io/badge/Interface-PySide6-41CD52?style=for-the-badge&logo=qt&logoColor=white)
![Windows](https://img.shields.io/badge/Windows-Supported-0078D6?style=for-the-badge&logo=windows&logoColor=white)

</div>

---

## ✨ Что умеет

- 🎧 Скачивает по ссылке: трек, альбом, артиста, плейлист, «Мне нравится»
- 🧾 Показывает, что будет скачано: обложку, название, число треков
- 🎚️ Качество: Lossless (FLAC), высокое (AAC 256) или обычное (AAC 192)
- 🏷️ Теги и обложка в каждом файле
- ⏯️ Прерванную загрузку можно продолжить: вкладка «Незавершённые»
- 🗂️ Шаблоны путей с примером, как ляжет файл (⚙)
- 🔐 Вход по коду на странице Яндекса, токен вставлять не нужно
- 🌗 Светлая и тёмная тема — как в Windows

---

## 🚀 Запуск из исходников

Нужен Python 3.11 или новее.

```powershell
py -m venv .venv
.\.venv\Scripts\python -m pip install -e .
.\.venv\Scripts\python -m yandex_music_downloader_ui
```

Для разработки — с тестами и линтером:

```powershell
.\.venv\Scripts\python -m pip install -e ".[dev]"
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\python -m ruff check src tests
```

---

## 📦 Сборка exe

```powershell
.\.venv\Scripts\python -m pip install -e ".[build]"
.\.venv\Scripts\python scripts\build_exe.py
```

Результат — один файл `dist\YandexMusicDownloader.exe` (около 45 МБ). Скрипт сам рисует значок,
прописывает версию в свойства файла и запускает собранный exe с `--self-check`:
расшифровка, теги, хранилище токена, сертификаты и окно. Код выхода 0 — всё на месте.

### Конвейер на GitHub

- **`ci.yml`** — на каждый push и pull request в `dev` и `main`: ruff, тесты, сборка exe
  с `--self-check`. Собранный exe лежит в артефактах запуска 7 дней.
- **`release.yml`** — по тегу `v*`: тег сверяется с версией в
  `src/yandex_music_downloader_ui/__init__.py`, затем те же проверки и сборка,
  и создаётся **черновик** релиза с exe и `SHA256SUMS.txt`. Опубликовать его — вручную.

Выпуск версии: поднять `__version__`, закоммитить, затем

```powershell
git tag v2.0.0
git push origin v2.0.0
```

---

## 🔗 Какие ссылки понимает

```text
https://music.yandex.ru/album/11644078/track/6705392   трек
https://music.yandex.ru/track/6705392                  трек
https://music.yandex.ru/album/294912                   альбом
https://music.yandex.ru/artist/208167                  артист
https://music.yandex.ru/playlists/<uuid>               плейлист
https://music.yandex.ru/playlists/lk.<uuid>            «Мне нравится»
https://music.yandex.ru/users/<логин>/playlists/3      плейлист пользователя
```

Подходят и домены `.com`, `.by`, `.kz`, `.uz`.

---

## 🔐 Вход

Нажмите «Войти»: программа покажет код и кнопку «Открыть страницу» — на ней код и вводится.
Токен хранится в «Диспетчере учётных данных» Windows (запись `yandex-music-downloader-ui`).
Он не попадает ни в логи, ни в файл настроек. «Выйти» удаляет его оттуда.

Без подписки Плюс FLAC недоступен — скачается лучшее доступное качество.

---

## 📁 Где что лежит

| Что | Где |
|---|---|
| Музыка | папка из главного окна, по умолчанию `Music` в папке пользователя |
| Альбомы, треки, артисты | `{album_artist}/{album}/{number_padded} - {title}` |
| Плейлисты и «Мне нравится» | `{playlist}/{artists} - {title}` |
| Настройки и задания | `%APPDATA%\yandex-music-downloader-ui\` (`settings.json`, `jobs.sqlite`) |

Шаблоны меняются в окне ⚙. Там же список полей и кнопка «Открыть папку» с файлами программы.

---

## ⚠️ Важно

- Используйте программу в рамках правил сервиса.
- Скачанное — только для личного использования.

---

## 🙌 Благодарности

Проект вырос из **`yandex-music-downloader`** от `llistochek`
и GUI от `atyonekilla`, а с Яндекс.Музыкой работает через
**`yandex-music-api`** от `MarshalX`.

Спасибо авторам и контрибьюторам.

---

## 📄 Лицензия

См. файл `LICENSE`.
