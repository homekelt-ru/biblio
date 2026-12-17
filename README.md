# Biblio — свой аналог Calibre-Web

Лёгкое веб-приложение для просмотра и скачивания книг из библиотеки Calibre.
Стек: **Python 3.12 + FastAPI + Jinja2 + Tailwind CSS** (тёмная тема).
Библиотека читается из `metadata.db` в режиме **только чтение** — база не повреждается.

## Возможности (Фаза 1 — MVP)

- Главная: свежие книги, статистика библиотеки
- Страница книги: обложка, авторы, серия, теги, рейтинг, издатель, язык, описание
- **Мультформатность**: все форматы книги (EPUB, PDF, FB2, MOBI...) с кнопками скачивания
- **Чтение в браузере**: EPUB (epub.js), PDF (встроенный viewer) и **FB2** —
  FB2 на лету конвертируется в EPUB без внешних утилит; оглавление, темы, шрифты,
  прогресс, «продолжить чтение»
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
     - ./config:/config
     - /var/calibre:/books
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
| `user` | Всё выше + чтение EPUB/PDF в браузере, скачивание форматов, смена своего пароля, полки |
| `admin` | Всё выше + `/admin`: пользователи (создать, роль, сброс пароля, удалить), настройки, бэкап |

- **Открытый доступ** (админка → Настройки → «Открытый доступ: чтение и скачивание без входа»):
  если библиотека локальная и для личного пользования — включите галочку, и гостям будет доступно
  чтение в браузере и скачивание без логина. По умолчанию выключено. Полки и админка остаются
  только для вошедших; OPDS в этом режиме тоже работает без логина/пароля.
- Регистрация самостоятельных пользователей **выключена** по умолчанию; включается в админке.
- Пароли — PBKDF2-SHA256 с солью; сессии — HttpOnly-cookie, CSRF-токены на всех формах.
- Данные пользователей хранятся отдельно от библиотеки: `CONFIG_DIR/app.db`
  (том `./config:/config` в compose).

## Админка: загрузка и метаданные (Фаза 4)

- **Загрузка книги** — кнопка «Загрузить книгу» на главной (для админа) или `/upload`:
  файл (EPUB/PDF/FB2/MOBI/DJVU/TXT…), название и автор (необязательно — возьмутся из файла /
  «Неизвестный автор»). Файл сохраняется в библиотеку (`Автор/Название (id)/файл.ext`)
  и регистрируется в `metadata.db`.
- **Редактирование метаданных** — кнопка «Редактировать метаданные» на странице книги (админ):
  название, авторы (через запятую), серия и номер, теги, описание (HTML), издатель, язык, год.
- Для записи библиотека монтируется в контейнер **на запись** (`/var/calibre:/books`).
  Если загрузка/редактирование не нужны — можно вернуть `:ro`.
- **Полки** — личные коллекции книг каждого пользователя: «Полки» в навигации →
  создать полку; на странице книги — кнопки полок (добавить/убрать, ✓ — книга на полке).

## OPDS и конвертация (Фаза 5)

- **OPDS-каталог** для ридеров (Moon+ Reader, KOReader, PocketBook и др.):
  `http://IP:8084/opds` — навигация (все книги, авторы, серии, поиск).
  Скачивание в OPDS-клиенте — по **HTTP Basic** (логин/пароль пользователя Biblio),
  обычное браузерное скачивание работает как раньше — по сессии.
- **Конвертация** (админ, на странице книги): кнопка «Конвертировать в EPUB/PDF»,
  если доступен бинарник Calibre `ebook-convert` (ищется в `EBOOK_CONVERT`, `PATH`,
  `/usr/bin/ebook-convert`, `/opt/calibre/ebook-convert`). Без Calibre кнопка
  не показывается. Для контейнера: поставьте Calibre в образ или смонтируйте
  бинарник и задайте `EBOOK_CONVERT=/путь/к/ebook-convert`.

## HTTPS за реверс-прокси (Фаза 6)

- Приложение доверяет заголовкам `X-Forwarded-*` (uvicorn запущен с `--proxy-headers
  --forwarded-allow-ips=*`) — за HTTPS-прокси cookie сессии и CSRF автоматически
  получают флаг `Secure`.
- Примеры конфигов в `deploy/`:
  - `deploy/Caddyfile.example` — Caddy с автоматическим TLS (Let's Encrypt);
  - `deploy/nginx.conf.example` — nginx + TLS (не забудьте `client_max_body_size 500m`
    для загрузки книг и `proxy_set_header X-Forwarded-Proto $scheme;`).
- Порты приложения (8084) при этом наружу не публикуйте.

## Бэкапы (Фаза 6)

- **В админке**: кнопка «Скачать бэкап» (`/admin/backup`) — tar.gz с согласованными
  снимками `app.db` и `metadata.db` (SQLite backup API, безопасно на работающем приложении).
- **CLI + cron**: `tools/backup.py` — то же самое + ротация (`--keep N`) и опционально
  `--with-books` (включая файлы книг):

  ```bash
  docker run --rm \
    -v /opt/calibre/config:/config:ro -v /var/calibre:/books:ro \
    -v /opt/calibre/backups:/backups -v /opt/calibre/tools:/tools:ro \
    python:3.12-slim python3 /tools/backup.py --config /config --library /books \
    --out /backups --keep 14
  ```

  Пример cron (ежедневно в 3:15):
  ```
  15 3 * * * docker run --rm -v /opt/calibre/config:/config:ro -v /var/calibre:/books:ro -v /opt/calibre/backups:/backups -v /opt/calibre/tools:/tools:ro python:3.12-slim python3 /tools/backup.py --config /config --library /books --out /backups --keep 14 >> /var/log/biblio-backup.log 2>&1
  ```

- **Восстановление**: остановить контейнер, распаковать архив: `app.db` → в `config/`,
  `metadata.db` → в корень библиотеки; запустить контейнер. Файлы книг восстанавливаются
  отдельно (rsync / снапшоты ZFS) или из архива `--with-books`.

## Тесты (Фаза 6)

```bash
pip install -r requirements-dev.txt
python3 -m pytest -q tests
```

17 тестов: гостевой доступ, вход/выход/CSRF, роли и ограничения, админка
(пользователи, защиты), смена пароля, регистрация, загрузка и редактирование,
полки, OPDS/Basic-auth, бэкапы, `Secure`-cookie за HTTPS-прокси.

## Переменные окружения

| Переменная   | По умолчанию | Что делает                          |
|--------------|--------------|-------------------------------------|
| `LIBRARY_PATH` | `/books`   | Путь к библиотеке Calibre внутри контейнера |
| `CONFIG_DIR`   | `/config`  | Где хранить `app.db` (пользователи, настройки) |
| `APP_NAME`     | `Biblio`  | Имя в шапке и заголовках            |
| `EBOOK_CONVERT`| авто      | Путь к бинарнику Calibre для конвертации |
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
- [x] Фаза 2: ридер EPUB (epub.js) + PDF в браузере, «продолжить чтение» (+ FB2 через конвертацию в EPUB на лету)
- [x] Фаза 3: пользователи и роли (admin/user/guest), сессии, CSRF, админка пользователей
- [x] Фаза 4: админка — загрузка книг, редактирование метаданных, полки
- [x] Фаза 5: OPDS-каталог (Basic auth), конвертация EPUB/PDF через ebook-convert
- [x] Фаза 6 (часть): HTTPS за реверс-прокси, бэкапы (UI + CLI + cron), тесты (pytest)
- [ ] Фаза 6 (осталось): синхронизация с Kobo, CI