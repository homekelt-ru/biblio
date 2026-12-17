# Biblio — свой аналог Calibre-Web

Лёгкое веб-приложение для просмотра и скачивания книг из библиотеки Calibre.
Стек: **Python 3.12 + FastAPI + Jinja2 + Tailwind CSS** (тёмная тема).
Библиотека читается из `metadata.db` в режиме **только чтение** — база не повреждается.

## Возможности (Фаза 1 — MVP)

- Главная: свежие книги, статистика библиотеки
- Страница книги: обложка, авторы, серия, теги, рейтинг, издатель, язык, описание
- **Мультформатность**: все форматы книги (EPUB, PDF, FB2, MOBI...) с кнопками скачивания
- Авторы / Серии / Жанры
- Поиск по названию и автору
- Обложки с кэшированием, плейсхолдер при отсутствии обложки
- Адаптивная современная тёмная тема

## Установка одним файлом

На сервере (sudo; Docker установщик поставит сам, если его нет):

```bash
curl -fsSL https://raw.githubusercontent.com/homekelt-ru/biblio/main/install.sh \
  | sudo bash -s -- --library /var/calibre
```

Или скачать скрипт и запустить:

```bash
curl -fsSLO https://raw.githubusercontent.com/homekelt-ru/biblio/main/install.sh
sudo bash install.sh --library /var/calibre --port 8084
```

Опции:

| Флаг | Что делает | По умолчанию |
|---|---|---|
| `-l, --library PATH` | Папка библиотеки Calibre (где лежит `metadata.db`) | `/var/calibre` |
| `-p, --port PORT` | Порт веб-интерфейса | `8084` |
| `-d, --dir PATH` | Папка установки приложения | `/opt/calibre` |
| `-y, --yes` | Без интерактивных вопросов | — |
| `-h, --help` | Справка | — |

Что делает скрипт: проверяет папку библиотеки → ставит Docker, если его нет →
клонирует/обновляет репозиторий → пишет `docker-compose.yml` с вашим путём и портом →
`docker compose up -d --build` → ждёт `/health` → печатает адрес.
Повторный запуск скрипта обновляет установку (`git pull` + пересборка).

## Быстрый старт вручную (Docker)

1. Скопируйте папку `calibre-lite` на сервер.
2. В `docker-compose.yml` укажите путь к своей библиотеке Calibre
   (папка, где лежит `metadata.db`):

   ```yaml
   volumes:
     - /var/calibre:/books:ro
   ```

3. Запустите:

   ```bash
   docker compose up -d --build
   ```

4. Откройте `http://IP-сервера:8084`.

Порт 8084 выбран, чтобы не конфликтовать с существующим Calibre-Web на 8083.

## Импорт папок с книгами (когда нет metadata.db / книга не в базе)

Если книги лежат в корне библиотеки папками (как `Автор/Название (ID)/файл.epub`),
но в `metadata.db` их нет — их можно зарегистрировать скриптом
`tools/import_folders.py`. Если `metadata.db` вообще отсутствует, он создаётся
из шаблона `tools/empty_metadata.db` (пустая библиотека Calibre).

```bash
# посмотреть, что будет добавлено (ничего не меняет)
docker run --rm -v /var/calibre:/books -v /opt/calibre:/app:ro python:3.12-slim \
  python3 /app/tools/import_folders.py --library /books --dry-run

# добавить
docker run --rm -v /var/calibre:/books -v /opt/calibre:/app:ro python:3.12-slim \
  python3 /app/tools/import_folders.py --library /books

# или конкретную папку
docker run --rm -v /var/calibre:/books -v /opt/calibre:/app:ro python:3.12-slim \
  python3 /app/tools/import_folders.py --library /books --book-dir "Автор/Книга (187)"
```

Скрипт берёт автора из родительской папки, название — из имени папки (суффикс
` (ID)` обрезается), форматы — из файлов внутри, обложку — из `cover.jpg/png`.
Существующие записи не изменяются, файлы не перемещаются.

## Пользователи и роли (Фаза 3)

При первом запуске в `CONFIG_DIR/app.db` создаётся администратор:
**`admin` / `admin123`** — сразу смените пароль в профиле (`/account`) или через админку.

| Кто | Что может |
|---|---|
| Гость (не вошёл) | Смотреть каталог, поиск, страницы книг/авторов/серий/тегов/обложки |
| `user` | Всё выше + чтение EPUB/PDF в браузере, скачивание форматов, смена своего пароля |
| `admin` | Всё выше + `/admin`: пользователи (создать, роль, сброс пароля, удалить), настройка регистрации |

- Регистрация самостоятельных пользователей **выключена** по умолчанию; включается в админке.
- Пароли — PBKDF2-SHA256 с солью; сессии — HttpOnly-cookie, CSRF-токены на всех формах.
- Данные пользователей хранятся отдельно от библиотеки: `CONFIG_DIR/app.db`
  (том `./config:/config` в compose).

## Переменные окружения

| Переменная   | По умолчанию | Что делает                          |
|--------------|--------------|-------------------------------------|
| `LIBRARY_PATH` | `/books`   | Путь к библиотеке Calibre внутри контейнера |
| `CONFIG_DIR`   | `/config`  | Где хранить `app.db` (пользователи, настройки) |
| `APP_NAME`     | `Biblio`  | Имя в шапке и заголовках            |
| `TZ`           | —          | Часовой пояс                        |

## Запуск без Docker (разработка)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
LIBRARY_PATH=/путь/к/библиотеке python3 -m uvicorn app.main:app --port 8084
```

## Пересборка CSS (Tailwind)

CSS скомпилирован и лежит в `app/static/css/app.css`. После правок шаблонов:

```bash
npx tailwindcss -c tailwind.config.js -i input.css -o app/static/css/app.css --minify
```

## Дорожная карта

- [x] Фаза 1: библиотека, поиск, авторы/серии/жанры, скачивание
- [x] Фаза 2: ридер EPUB (epub.js) + PDF в браузере, «продолжить чтение»
- [x] Фаза 3: пользователи и роли (admin/user/guest), сессии, CSRF, админка пользователей
- [ ] Фаза 4: админка — загрузка, редактирование метаданных, полки
- [ ] Фаза 5: OPDS, конвертация через ebook-convert, синхронизация с Kobo