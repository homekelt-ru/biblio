"""Запись в библиотеку Calibre: загрузка книг и редактирование метаданных.

Используется только администратором (см. main.py). Пишет в metadata.db и
создаёт папки/файлы в стиле Calibre: Автор/Название (id)/Название.ext.
"""
import os
import re
import shutil
import sqlite3
import subprocess
import uuid
from datetime import datetime, timezone

from . import calibre_db

CONVERT_TARGETS = ("EPUB", "PDF", "MOBI", "AZW3")

BOOK_EXTS = {
    "epub", "pdf", "fb2", "mobi", "azw3", "azw", "djvu", "txt", "cbz", "cbr",
    "doc", "docx", "rtf", "html", "htm", "odt", "lit", "prc", "pdb", "lrf",
    "chm", "snb", "tcr", "fbz",
}
ARTICLES = (
    "a", "an", "the", "der", "die", "das", "ein", "eine", "le", "la", "les",
    "un", "une", "el", "los", "las", "il", "lo", "gli", "o", "os", "as",
    "um", "uma", "de", "het", "een", "en", "et", "det", "den",
)
BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _title_sort(s):
    """Аналог функции title_sort() из Calibre (нужна триггерам books/series)."""
    s = s or ""
    m = re.match(r"^\s*(\S+)\s+(.*\S)\s*$", s)
    if m and m.group(1).lower().strip(".,") in ARTICLES:
        return f"{m.group(2)}, {m.group(1)}"
    return s


def _conn():
    path = os.path.join(calibre_db.LIBRARY_PATH, "metadata.db")
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    con.create_function("title_sort", 1, _title_sort)
    con.create_function("uuid4", 0, lambda: str(uuid.uuid4()))
    return con


def safe_name(name: str) -> str:
    """Имя файла/папки, безопасное для файловой системы."""
    name = BAD_CHARS.sub("_", (name or "").strip()).strip(" .")
    return name or "untitled"


def author_sort(name: str) -> str:
    parts = (name or "").split()
    if len(parts) >= 2:
        return f"{parts[-1]}, {' '.join(parts[:-1])}"
    return name or ""


def _get_or_create(con, table, name, extra_cols=None):
    """Найти/создать запись по имени (регистронезависимо)."""
    row = con.execute(f"SELECT id FROM {table} WHERE lower(name) = lower(?)", (name,)).fetchone()
    if row:
        return row["id"]
    cols, vals = ["name"], [name]
    if table == "publishers":
        cols.append("sort"); vals.append(name)
    elif extra_cols:
        for k, v in extra_cols.items():
            cols.append(k); vals.append(v)
    q = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})"
    return con.execute(q, vals).lastrowid


def add_book(fileobj, filename: str, title: str = "", author: str = "") -> int:
    """Сохранить загруженный файл в библиотеку и добавить запись в metadata.db."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in BOOK_EXTS:
        raise ValueError("Неподдерживаемый формат файла: " + (ext or "без расширения"))
    title = (title or "").strip() or os.path.splitext(os.path.basename(filename))[0].strip() or "Без названия"
    author = (author or "").strip() or "Неизвестный автор"

    lib = calibre_db.LIBRARY_PATH
    con = _conn()
    dest = None
    try:
        book_id = con.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM books").fetchone()[0]
        author_id = _get_or_create(con, "authors", author, {"sort": author_sort(author), "link": ""})
        rel = f"{safe_name(author)}/{safe_name(title)} ({book_id})"
        folder = os.path.join(lib, *rel.split("/"))
        os.makedirs(folder, exist_ok=True)
        fname = f"{safe_name(title)}.{ext}"
        dest = os.path.join(folder, fname)
        size = 0
        with open(dest, "wb") as f:
            while True:
                chunk = fileobj.read(1024 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                size += len(chunk)

        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S+00:00")
        con.execute(
            "INSERT INTO books (id, title, sort, timestamp, author_sort, path, has_cover, uuid) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (book_id, title, title, now, author_sort(author), rel, 0, str(uuid.uuid4())))
        con.execute("INSERT INTO books_authors_link (book, author) VALUES (?,?)",
                    (book_id, author_id))
        con.execute("INSERT INTO data (book, format, uncompressed_size, name) VALUES (?,?,?,?)",
                    (book_id, ext.upper(), size, fname))
        con.commit()
        return book_id
    except Exception:
        con.rollback()
        if dest and os.path.isfile(dest):
            try:
                os.remove(dest)
            except OSError:
                pass
        raise
    finally:
        con.close()


def ebook_convert_bin():
    """Путь к Calibre ebook-convert (env EBOOK_CONVERT, PATH, /usr/bin, /opt/calibre)."""
    candidates = [os.environ.get("EBOOK_CONVERT"), shutil.which("ebook-convert"),
                  "/usr/bin/ebook-convert", "/opt/calibre/ebook-convert"]
    for cand in candidates:
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def convert_book(book_id: int, target: str) -> str:
    """Конвертировать книгу в target через ebook-convert и добавить формат в metadata.db."""
    target = (target or "").upper()
    if target not in CONVERT_TARGETS:
        raise ValueError("Неподдерживаемый целевой формат")
    binpath = ebook_convert_bin()
    if not binpath:
        raise ValueError("ebook-convert не установлен в системе/контейнере")
    book = calibre_db.get_book(book_id)
    if not book:
        raise ValueError("Книга не найдена")
    if any(f["format"] == target for f in book["formats"]):
        raise ValueError(f"Формат {target} уже есть у этой книги")
    sources = [f for f in book["formats"] if f["format"] != target]
    if not sources:
        raise ValueError("Нет исходного формата для конвертации")
    src = sources[0]
    srcpath = calibre_db.format_info(book_id, src["format"])
    if not srcpath:
        raise ValueError("Файл исходного формата не найден на диске")
    book_dir = calibre_db.book_dir(book_id)
    # если исходный файл называется как целевой — добавим суффикс к имени
    outname = f"{safe_name(book['title'])}.{target.lower()}"
    outpath = os.path.join(book_dir, outname)
    if os.path.abspath(outpath) == os.path.abspath(srcpath):
        outname = f"{safe_name(book['title'])}-{target.lower()}.{target.lower()}"
        outpath = os.path.join(book_dir, outname)
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    try:
        res = subprocess.run([binpath, srcpath, outpath], capture_output=True, text=True,
                             timeout=600, env=env)
    except subprocess.TimeoutExpired:
        raise ValueError("Конвертация заняла слишком долго")
    except OSError as e:
        raise ValueError(f"Не удалось запустить ebook-convert: {e}")
    if res.returncode != 0 or not os.path.isfile(outpath):
        lines = (res.stderr or res.stdout or "").strip().splitlines()
        raise ValueError("Ошибка конвертации: " + (lines[-1][:200] if lines else "неизвестно"))
    size = os.path.getsize(outpath)
    con = _conn()
    try:
        con.execute("DELETE FROM data WHERE book = ? AND format = ?", (book_id, target))
        con.execute("INSERT INTO data (book, format, uncompressed_size, name) VALUES (?,?,?,?)",
                    (book_id, target, size, outname))
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return outname


def update_book(book_id: int, *, title: str, authors, series: str = "", series_index=None,
                tags=(), description: str = "", publisher: str = "", language: str = "",
                year: str = ""):
    """Обновить метаданные книги в metadata.db (название, авторы, серия, теги и т.д.)."""
    title = (title or "").strip()
    if not title:
        raise ValueError("Название не может быть пустым")
    authors = [a.strip() for a in (authors or []) if a and a.strip()] or ["Неизвестный автор"]

    con = _conn()
    try:
        if not con.execute("SELECT 1 FROM books WHERE id = ?", (book_id,)).fetchone():
            raise ValueError("Книга не найдена")

        con.execute("UPDATE books SET title = ?, author_sort = ? WHERE id = ?",
                    (title, author_sort(authors[0]), book_id))

        con.execute("DELETE FROM books_authors_link WHERE book = ?", (book_id,))
        for a in authors:
            aid = _get_or_create(con, "authors", a, {"sort": author_sort(a), "link": ""})
            con.execute("INSERT INTO books_authors_link (book, author) VALUES (?,?)",
                        (book_id, aid))

        con.execute("DELETE FROM books_series_link WHERE book = ?", (book_id,))
        series = (series or "").strip()
        if series:
            sid = _get_or_create(con, "series", series, {"sort": _title_sort(series)})
            con.execute("INSERT INTO books_series_link (book, series) VALUES (?,?)",
                        (book_id, sid))
            try:
                idx = float(str(series_index).replace(",", ".")) if str(series_index).strip() else 1.0
            except ValueError:
                idx = 1.0
            con.execute("UPDATE books SET series_index = ? WHERE id = ?", (idx, book_id))
        else:
            con.execute("UPDATE books SET series_index = NULL WHERE id = ?", (book_id,))

        con.execute("DELETE FROM books_tags_link WHERE book = ?", (book_id,))
        seen = set()
        for t in tags or ():
            t = t.strip()
            if not t or t.lower() in seen:
                continue
            seen.add(t.lower())
            tid = _get_or_create(con, "tags", t)
            con.execute("INSERT INTO books_tags_link (book, tag) VALUES (?,?)", (book_id, tid))

        con.execute("DELETE FROM comments WHERE book = ?", (book_id,))
        if (description or "").strip():
            con.execute("INSERT INTO comments (book, text) VALUES (?,?)",
                        (book_id, description.strip()))

        con.execute("DELETE FROM books_publishers_link WHERE book = ?", (book_id,))
        publisher = (publisher or "").strip()
        if publisher:
            pid = _get_or_create(con, "publishers", publisher)
            con.execute("INSERT INTO books_publishers_link (book, publisher) VALUES (?,?)",
                        (book_id, pid))

        con.execute("DELETE FROM books_languages_link WHERE book = ?", (book_id,))
        language = (language or "").strip().lower()
        if language:
            row = con.execute("SELECT id FROM languages WHERE lower(lang_code) = lower(?)",
                              (language,)).fetchone()
            if row:
                lid = row["id"]
            else:
                lid = con.execute("INSERT INTO languages (lang_code) VALUES (?)",
                                  (language,)).lastrowid
            con.execute("INSERT INTO books_languages_link (book, lang_code, item_order) "
                        "VALUES (?,?,1)", (book_id, lid))

        year = (year or "").strip()
        if year:
            if not re.fullmatch(r"\d{4}", year):
                raise ValueError("Год должен состоять из 4 цифр")
            con.execute("UPDATE books SET pubdate = ? WHERE id = ?",
                        (f"{year}-01-01 00:00:00+00:00", book_id))

        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()