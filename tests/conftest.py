import os
import re
import shutil
import sqlite3
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_DB = ROOT / "tools" / "empty_metadata.db"

FB2_SAMPLE = """<?xml version="1.0" encoding="utf-8"?>
<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0" xmlns:l="http://www.w3.org/1999/xlink">
<description><title-info><genre>sf</genre>
<author><first-name>Иван</first-name><last-name>Петров</last-name></author>
<book-title>Тёмная материя</book-title><lang>ru</lang></title-info></description>
<body><title><p>Тёмная материя</p></title>
<section><title><p>Глава 1</p></title><p>Первый абзац.</p><p>Второй абзац.</p></section>
<section><title><p>Глава 2</p></title><p>Ещё абзац.</p></section>
</body></FictionBook>"""


def build_library(lib: Path):
    """Создаёт временную Calibre-библиотеку: metadata.db из шаблона + 2 книги."""
    lib.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(TEMPLATE_DB, lib / "metadata.db")
    con = sqlite3.connect(lib / "metadata.db")
    con.create_function("title_sort", 1, lambda s: s or "")
    con.create_function("uuid4", 0, lambda: str(uuid.uuid4()))
    con.execute("INSERT INTO authors (id, name, sort, link) VALUES (1, 'Иван Петров', 'Петров, Иван', '')")
    con.execute(
        "INSERT INTO books (id, title, sort, timestamp, author_sort, path, has_cover, uuid) "
        "VALUES (1, 'Путешествие к звёздам', 'Путешествие к звёздам', '2026-05-01 10:00:00+00:00', "
        "'Петров, Иван', 'Иван Петров/Путешествие к звёздам (1)', 0, ?)", (str(uuid.uuid4()),))
    con.execute(
        "INSERT INTO books (id, title, sort, timestamp, author_sort, path, has_cover, uuid) "
        "VALUES (2, 'Тёмная материя', 'Тёмная материя', '2026-04-01 10:00:00+00:00', "
        "'Петров, Иван', 'Иван Петров/Тёмная материя (2)', 0, ?)", (str(uuid.uuid4()),))
    con.executemany("INSERT INTO books_authors_link (book, author) VALUES (?,?)", [(1, 1), (2, 1)])
    con.executemany("INSERT INTO data (book, format, uncompressed_size, name) VALUES (?,?,?,?)", [
        (1, "EPUB", 10, "Путешествие к звёздам.epub"),
        (1, "PDF", 10, "Путешествие к звёздам.pdf"),
        (2, "FB2", 10, "Тёмная материя.fb2"),
    ])
    con.execute("INSERT INTO comments (book, text) VALUES (1, '<p>Описание</p>')")
    con.commit()
    con.close()
    files = {
        "Иван Петров/Путешествие к звёздам (1)": ["Путешествие к звёздам.epub", "Путешествие к звёздам.pdf"],
        "Иван Петров/Тёмная материя (2)": ["Тёмная материя.fb2"],
    }
    for rel, names in files.items():
        d = lib / rel
        d.mkdir(parents=True, exist_ok=True)
        for n in names:
            content = FB2_SAMPLE.encode("utf-8") if n.endswith(".fb2") else b"dummy-book-content"
            (d / n).write_bytes(content)


def csrf_from(text: str) -> str:
    m = re.search(r'name="csrf" value="([^"]+)"', text)
    assert m, "csrf token not found in page"
    return m.group(1)


class Client:
    """Обёртка над TestClient: без автопереходов по редиректам + хелперы."""

    def __init__(self, tc, lib, cfg):
        self.tc = tc
        self.lib = lib
        self.cfg = cfg

    def get(self, url, **kw):
        kw.setdefault("follow_redirects", False)
        return self.tc.get(url, **kw)

    def post(self, url, **kw):
        kw.setdefault("follow_redirects", False)
        return self.tc.post(url, **kw)

    def csrf(self, url="/"):
        return csrf_from(self.get(url).text)

    def login(self, username, password, nxt="/"):
        token = self.csrf("/login")
        return self.post("/login", data={"username": username, "password": password,
                                         "csrf": token, "next": nxt})

    def logout(self):
        token = self.csrf("/")
        return self.post("/logout", data={"csrf": token})

    def new_client(self):
        return Client(type(self.tc)(self.tc.app), self.lib, self.cfg)


@pytest.fixture()
def app_client(tmp_path, monkeypatch):
    cfg = tmp_path / "config"
    lib = tmp_path / "library"
    build_library(lib)
    monkeypatch.setenv("CONFIG_DIR", str(cfg))
    monkeypatch.setenv("LIBRARY_PATH", str(lib))
    monkeypatch.delenv("EBOOK_CONVERT", raising=False)
    for name in [m for m in list(sys.modules) if m == "app" or m.startswith("app.")]:
        del sys.modules[name]
    from fastapi.testclient import TestClient
    from app import main
    with TestClient(main.app) as tc:
        yield Client(tc, lib, cfg)