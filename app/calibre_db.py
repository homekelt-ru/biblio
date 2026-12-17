"""Чтение базы Calibre (metadata.db) в режиме только-чтение.

Схема: таблицы books, authors, data, comments, series, tags,
publishers, languages, ratings и связующие *_link таблицы.
База открывается строго read-only (uri mode=ro), чтобы не повредить
библиотеку, даже если Calibre открыт параллельно.
"""
import os
import sqlite3
from contextlib import contextmanager

LIBRARY_PATH = os.environ.get("LIBRARY_PATH", "/books")

# Поля для карточки книги (id, title, timestamp, has_cover, авторы одной строкой)
_BOOK_FIELDS = """
    b.id, b.title, b.timestamp, b.has_cover,
    (SELECT group_concat(a.name, ', ')
       FROM books_authors_link l JOIN authors a ON a.id = l.author
      WHERE l.book = b.id) AS authors
"""


def _ulower(s):
    return s.lower() if s is not None else ""


@contextmanager
def connect():
    path = os.path.join(LIBRARY_PATH, "metadata.db")
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    # SQLite lower()/LIKE не умеют регистр для кириллицы — регистрируем Python-lower
    con.create_function("ulower", 1, _ulower)
    try:
        yield con
    finally:
        con.close()


def stats():
    with connect() as con:
        return {
            "books": con.execute("SELECT COUNT(*) FROM books").fetchone()[0],
            "authors": con.execute("SELECT COUNT(*) FROM authors").fetchone()[0],
            "series": con.execute("SELECT COUNT(*) FROM series").fetchone()[0],
            "formats": con.execute("SELECT COUNT(DISTINCT format) FROM data").fetchone()[0],
        }


def recent_books(limit, offset):
    with connect() as con:
        rows = con.execute(
            f"SELECT {_BOOK_FIELDS} FROM books b "
            "ORDER BY b.timestamp DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
    return [dict(r) for r in rows]


def search_books(q, limit, offset):
    q = (q or "").lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    like = f"%{q}%"
    with connect() as con:
        rows = con.execute(
            f"""SELECT {_BOOK_FIELDS} FROM books b
                WHERE ulower(b.title) LIKE :q ESCAPE '\\'
                   OR EXISTS (SELECT 1 FROM books_authors_link l
                              JOIN authors a ON a.id = l.author
                              WHERE l.book = b.id AND ulower(a.name) LIKE :q ESCAPE '\\')
                ORDER BY b.timestamp DESC LIMIT :limit OFFSET :offset""",
            {"q": like, "limit": limit, "offset": offset},
        ).fetchall()
    return [dict(r) for r in rows]


def books_by_ids(ids):
    """Карточки книг по списку id (порядок сохраняется)."""
    ids = [int(i) for i in ids]
    if not ids:
        return []
    with connect() as con:
        q = ",".join("?" * len(ids))
        rows = con.execute(f"SELECT {_BOOK_FIELDS} FROM books b WHERE b.id IN ({q})", ids).fetchall()
    by_id = {r["id"]: dict(r) for r in rows}
    return [by_id[i] for i in ids if i in by_id]


def get_book(book_id):
    with connect() as con:
        book = con.execute(
            f"SELECT {_BOOK_FIELDS}, b.pubdate FROM books b WHERE b.id = ?",
            (book_id,),
        ).fetchone()
        if book is None:
            return None
        book = dict(book)
        book["authors"] = [dict(r) for r in con.execute(
            "SELECT a.id, a.name FROM books_authors_link l "
            "JOIN authors a ON a.id = l.author WHERE l.book = ?", (book_id,))]
        book["series"] = [dict(r) for r in con.execute(
            "SELECT s.id, s.name, b.series_index FROM books_series_link bsl "
            "JOIN series s ON s.id = bsl.series JOIN books b ON b.id = bsl.book "
            "WHERE bsl.book = ?", (book_id,))]
        book["tags"] = [dict(r) for r in con.execute(
            "SELECT t.id, t.name FROM books_tags_link bl JOIN tags t ON t.id = bl.tag "
            "WHERE bl.book = ? ORDER BY t.name", (book_id,))]
        c = con.execute("SELECT text FROM comments WHERE book = ?", (book_id,)).fetchone()
        book["description"] = c["text"] if c else ""
        p = con.execute(
            "SELECT p.name FROM books_publishers_link bl JOIN publishers p ON p.id = bl.publisher "
            "WHERE bl.book = ?", (book_id,)).fetchone()
        book["publisher"] = p["name"] if p else None
        lang = con.execute(
            "SELECT l.lang_code FROM books_languages_link bl "
            "JOIN languages l ON l.id = bl.lang_code WHERE bl.book = ? "
            "ORDER BY bl.item_order LIMIT 1", (book_id,)).fetchone()
        book["language"] = lang["lang_code"] if lang else None
        r = con.execute(
            "SELECT rt.rating FROM books_ratings_link bl JOIN ratings rt ON rt.id = bl.rating "
            "WHERE bl.book = ?", (book_id,)).fetchone()
        book["rating"] = (r["rating"] / 2) if r else None
        book["formats"] = [dict(r) for r in con.execute(
            "SELECT format, name, uncompressed_size FROM data "
            "WHERE book = ? ORDER BY format", (book_id,))]
    return book


def get_author(author_id):
    with connect() as con:
        row = con.execute("SELECT id, name FROM authors WHERE id = ?", (author_id,)).fetchone()
    return dict(row) if row else None


def list_authors():
    with connect() as con:
        rows = con.execute(
            "SELECT a.id, a.name, COUNT(l.book) AS cnt FROM authors a "
            "JOIN books_authors_link l ON l.author = a.id "
            "GROUP BY a.id ORDER BY a.name").fetchall()
    return [dict(r) for r in rows]


def books_by_author(author_id):
    with connect() as con:
        rows = con.execute(
            f"SELECT {_BOOK_FIELDS} FROM books b "
            "JOIN books_authors_link l ON l.book = b.id "
            "WHERE l.author = ? ORDER BY b.title", (author_id,)).fetchall()
    return [dict(r) for r in rows]


def list_series():
    with connect() as con:
        rows = con.execute(
            "SELECT s.id, s.name, COUNT(bl.book) AS cnt FROM series s "
            "JOIN books_series_link bl ON bl.series = s.id "
            "GROUP BY s.id ORDER BY s.name").fetchall()
    return [dict(r) for r in rows]


def get_series(series_id):
    with connect() as con:
        row = con.execute("SELECT id, name FROM series WHERE id = ?", (series_id,)).fetchone()
    return dict(row) if row else None


def books_by_series(series_id):
    with connect() as con:
        rows = con.execute(
            f"SELECT {_BOOK_FIELDS}, b.series_index AS series_index FROM books b "
            "JOIN books_series_link bsl ON bsl.book = b.id "
            "WHERE bsl.series = ? ORDER BY b.series_index", (series_id,)).fetchall()
    return [dict(r) for r in rows]


def list_tags():
    with connect() as con:
        rows = con.execute(
            "SELECT t.id, t.name, COUNT(bl.book) AS cnt FROM tags t "
            "JOIN books_tags_link bl ON bl.tag = t.id "
            "GROUP BY t.id ORDER BY cnt DESC").fetchall()
    return [dict(r) for r in rows]


def get_tag(tag_id):
    with connect() as con:
        row = con.execute("SELECT id, name FROM tags WHERE id = ?", (tag_id,)).fetchone()
    return dict(row) if row else None


def books_by_tag(tag_id):
    with connect() as con:
        rows = con.execute(
            f"SELECT {_BOOK_FIELDS} FROM books b "
            "JOIN books_tags_link bl ON bl.book = b.id "
            "WHERE bl.tag = ? ORDER BY b.title", (tag_id,)).fetchall()
    return [dict(r) for r in rows]


# ---------- файлы на диске ----------

def book_dir(book_id):
    """Абсолютный путь к папке книги (books.path относительно корня библиотеки)."""
    with connect() as con:
        row = con.execute("SELECT path FROM books WHERE id = ?", (book_id,)).fetchone()
    if not row or not row["path"]:
        return None
    return os.path.normpath(os.path.join(LIBRARY_PATH, row["path"]))


def cover_path(book_id):
    d = book_dir(book_id)
    if not d:
        return None
    for name in ("cover.jpg", "cover.jpeg", "cover.png", "cover.webp"):
        p = os.path.join(d, name)
        if os.path.isfile(p):
            return p
    return None


def format_info(book_id, fmt):
    """Путь к файлу формата; None если нет Suchого файла / защита от path traversal."""
    with connect() as con:
        row = con.execute(
            "SELECT name FROM data WHERE book = ? AND format = ?",
            (book_id, fmt.upper())).fetchone()
    if not row:
        return None
    d = book_dir(book_id)
    if not d:
        return None
    p = os.path.normpath(os.path.join(d, row["name"]))
    if not p.startswith(os.path.normpath(LIBRARY_PATH) + os.sep):
        return None
    if not os.path.isfile(p):
        return None
    return p