#!/usr/bin/env python3
"""Регистрирует папки с книгами в библиотеке Calibre (metadata.db).

Ситуация: папки/файлы книг скопированы в корень библиотеки вручную,
но записей о них в metadata.db нет → calibre-web и Biblio их не видят.

Скрипт находит такие папки, определяет автора (по родительской папке),
название (из имени папки, с обрезкой суффикса " (ID)") и форматы файлов,
и добавляет записи в metadata.db. Существующие записи не изменяются.

Использование:
  python3 tools/import_folders.py --library /books --dry-run   # что будет добавлено
  python3 tools/import_folders.py --library /books             # добавить
  python3 tools/import_folders.py --library /books --book-dir "Автор/Книга (187)"

Безопасность: скрипт НЕ трогает существующие книги, не удаляет и не
переименовывает файлы; только INSERT в books, authors, books_authors_link, data.
"""
import argparse
import os
import re
import shutil
import sqlite3
import sys
import uuid
from datetime import datetime, timezone

TEMPLATE_DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "empty_metadata.db")

BOOK_EXTS = {
    "epub", "pdf", "fb2", "mobi", "azw3", "azw", "djvu", "txt", "cbz", "cbr",
    "doc", "docx", "rtf", "html", "htm", "odt", "lit", "prc", "pdb", "lrf",
    "chm", "snb", "tcr", "fbz",
}
COVERS = ("cover.jpg", "cover.jpeg", "cover.png", "cover.webp")
ID_SUFFIX = re.compile(r"^(.*?)\s*\((\d+)\)\s*$")
ARTICLES = (
    "a", "an", "the", "der", "die", "das", "ein", "eine", "le", "la", "les",
    "un", "une", "el", "los", "las", "il", "lo", "gli", "o", "os", "as",
    "um", "uma", "de", "het", "een", "en", "et", "det", "den",
)


def title_sort(s):
    """Аналог функции title_sort() из Calibre: 'The Hobbit' → 'Hobbit, The'."""
    s = s or ""
    m = re.match(r"^\s*(\S+)\s+(.*\S)\s*$", s)
    if m and m.group(1).lower().strip(".,") in ARTICLES:
        return f"{m.group(2)}, {m.group(1)}"
    return s


def author_sort(name: str) -> str:
    parts = name.split()
    if len(parts) >= 2:
        return f"{parts[-1]}, {' '.join(parts[:-1])}"
    return name


def parse_folder(rel: str):
    """Из относительного пути папки книги → (title, wanted_id, author)."""
    folder = os.path.basename(rel)
    parent = os.path.dirname(rel)
    m = ID_SUFFIX.match(folder)
    if m:
        title, wanted_id = m.group(1).strip(), int(m.group(2))
    else:
        title, wanted_id = folder.strip(), None
    author = ""
    if parent:
        author = os.path.basename(parent).strip()
        if len(author) > 2 and author[0] == "(" and author[-1] == ")":
            author = author[1:-1].strip()
    return title or folder, wanted_id, author


def find_candidates(library: str, known_paths: set, book_dir: str | None):
    if book_dir:
        rel = book_dir.strip("/").replace(os.sep, "/")
        full = os.path.join(library, rel)
        if not os.path.isdir(full):
            sys.exit(f"Папка не найдена: {full}")
        return [rel]

    out = []
    for root, dirs, files in os.walk(library):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        rel = os.path.relpath(root, library)
        if rel == ".":
            continue
        rel = rel.replace(os.sep, "/")
        # уже зарегистрированная книга или её подпапка — пропускаем
        if any(rel == p or rel.startswith(p + "/") for p in known_paths):
            dirs.clear()
            continue
        book_files = [f for f in files
                      if os.path.splitext(f)[1].lower().lstrip(".") in BOOK_EXTS]
        if book_files:
            out.append(rel)
            dirs.clear()  # внутрь папки книги не спускаемся
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Добавить папки с книгами в metadata.db Calibre")
    ap.add_argument("--library", default=os.environ.get("LIBRARY_PATH", "/books"))
    ap.add_argument("--book-dir", help="конкретная папка относительно корня библиотеки")
    ap.add_argument("--dry-run", action="store_true", help="только показать, ничего не менять")
    args = ap.parse_args()

    lib = os.path.abspath(args.library)
    db_path = os.path.join(lib, "metadata.db")
    readonly = False
    if not os.path.isfile(db_path):
        if not os.path.isfile(TEMPLATE_DB):
            sys.exit(f"metadata.db не найден: {db_path} (и шаблон {TEMPLATE_DB} отсутствует)")
        if args.dry_run:
            print("metadata.db не найден — при запуске без --dry-run будет создана новая "
                  "библиотека из шаблона.")
            db_path, readonly = TEMPLATE_DB, True
        else:
            shutil.copyfile(TEMPLATE_DB, db_path)
            print(f"metadata.db не найден — создана новая библиотека из шаблона: {db_path}")

    if readonly:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30)
    else:
        con = sqlite3.connect(db_path, timeout=30)
    con.row_factory = sqlite3.Row
    # Функции, которые Calibre обычно регистрирует сам (нужны триггерам books/series)
    con.create_function("title_sort", 1, title_sort)
    con.create_function("uuid4", 0, lambda: str(uuid.uuid4()))

    known = {r["path"] for r in con.execute("SELECT path FROM books") if r["path"]}
    max_id = con.execute("SELECT COALESCE(MAX(id), 0) FROM books").fetchone()[0]

    candidates = find_candidates(lib, known, args.book_dir)
    if not candidates:
        print("Новых папок с книгами не найдено — все уже в metadata.db.")
        return 0

    added = []
    for rel in candidates:
        full = os.path.join(lib, rel)
        files = sorted(os.listdir(full))
        formats = [f for f in files
                   if os.path.isfile(os.path.join(full, f))
                   and os.path.splitext(f)[1].lower().lstrip(".") in BOOK_EXTS]
        if not formats:
            continue

        title, wanted_id, author = parse_folder(rel)

        # ID: из имени папки, если свободен, иначе следующий свободный
        book_id = None
        if wanted_id is not None and not con.execute(
                "SELECT 1 FROM books WHERE id = ?", (wanted_id,)).fetchone():
            book_id = wanted_id
        if book_id is None:
            max_id += 1
            book_id = max_id
        else:
            max_id = max(max_id, book_id)

        author_id = None
        if author:
            row = con.execute("SELECT id FROM authors WHERE lower(name) = lower(?)",
                              (author,)).fetchone()
            if row:
                author_id = row["id"]
            elif not args.dry_run:
                author_id = con.execute(
                    "INSERT INTO authors (name, sort, link) VALUES (?,?,?)",
                    (author, author_sort(author), "")).lastrowid

        has_cover = 1 if any(os.path.isfile(os.path.join(full, c)) for c in COVERS) else 0
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S+00:00")

        if not args.dry_run:
            con.execute(
                "INSERT INTO books (id, title, sort, timestamp, author_sort, path, has_cover, uuid) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (book_id, title, title, now,
                 author_sort(author) if author else None, rel, has_cover, str(uuid.uuid4())))
            if author_id:
                con.execute("INSERT INTO books_authors_link (book, author) VALUES (?,?)",
                            (book_id, author_id))
            for fname in formats:
                fmt = os.path.splitext(fname)[1].lower().lstrip(".").upper()
                size = os.path.getsize(os.path.join(full, fname))
                con.execute(
                    "INSERT INTO data (book, format, uncompressed_size, name) VALUES (?,?,?,?)",
                    (book_id, fmt, size, fname))

        added.append((book_id, title, author or "—", ", ".join(
            os.path.splitext(f)[1].lower().lstrip(".").upper() for f in formats)))

    if args.dry_run:
        con.rollback()
        print("DRY-RUN — изменения НЕ сохранены. Будет добавлено:")
    else:
        con.commit()
        print("Добавлено в metadata.db:")

    for book_id, title, author, fmts in added:
        print(f"  #{book_id:<5} {title} — {author} [{fmts}]")

    print(f"\nВсего: {len(added)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())