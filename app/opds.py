"""OPDS-каталог (Atom/XML) для ридеров: Moon+ Reader, KOReader, PocketBook и др.

Эндпоинты (см. main.py):
  /opds                  — навигация (каталоги)
  /opds/books            — все книги (постранично, acquisition)
  /opds/search?q=...     — поиск (acquisition)
  /opds/authors[/{id}]   — авторы / книги автора
  /opds/series[/{id}]    — серии / книги серии
Скачивание форматов — обычные /download/{id}/{FMT} (поддерживают HTTP Basic).
"""
import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import quote

ATOM = "http://www.w3.org/2005/Atom"
DC = "http://purl.org/dc/terms/"
OPDS = "http://opds-spec.org/2010/catalog"

ET.register_namespace("", ATOM)
ET.register_namespace("dc", DC)
ET.register_namespace("opds", OPDS)

NAV_TYPE = "application/atom+xml;profile=opds-catalog;kind=navigation"
ACQ_TYPE = "application/atom+xml;profile=opds-catalog;kind=acquisition"

MEDIA = {
    "EPUB": "application/epub+zip",
    "PDF": "application/pdf",
    "FB2": "application/x-fictionbook+xml",
    "MOBI": "application/x-mobipocket-ebook",
    "AZW3": "application/vnd.amazon.ebook",
    "TXT": "text/plain",
    "DJVU": "image/vnd.djvu",
    "CBZ": "application/vnd.comicbook+zip",
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _updated(ts) -> str:
    if not ts:
        return _now()
    s = str(ts).strip().replace(" ", "T")
    return s[:19] + "Z" if "T" in s else s


def _strip_html(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", " ", text or "")).strip()


def _sub(parent, tag, text=None, **attrs):
    el = ET.SubElement(parent, f"{{{ATOM}}}{tag}", attrs)
    if text is not None:
        el.text = text
    return el


def _xml(feed) -> str:
    return ET.tostring(feed, encoding="utf-8", xml_declaration=True).decode("utf-8")


def _feed(request, title, feed_id, self_path, kind):
    base = str(request.base_url).rstrip("/")
    feed = ET.Element(f"{{{ATOM}}}feed")
    _sub(feed, "id", f"urn:uuid:{feed_id}")
    _sub(feed, "title", title)
    _sub(feed, "updated", _now())
    author = _sub(feed, "author")
    _sub(author, "name", "Biblio")
    _sub(feed, "link", rel="self", href=base + self_path,
         type=NAV_TYPE if kind == "navigation" else ACQ_TYPE)
    _sub(feed, "link", rel="start", href=base + "/opds", type=NAV_TYPE)
    _sub(feed, "link", rel="search",
         href=base + "/opds/search?q={searchTerms}", type=ACQ_TYPE)
    return feed, base


def navigation_feed(request) -> str:
    feed, base = _feed(request, "Biblio", "opds-root", "/opds", "navigation")
    for title, subtitle, path in (
        ("Все книги", "Недавно добавленные", "/opds/books"),
        ("Авторы", "Книги по авторам", "/opds/authors"),
        ("Серии", "Книги по сериям", "/opds/series"),
        ("Поиск", "Поиск по названию и автору", "/opds/search?q={searchTerms}"),
    ):
        e = _sub(feed, "entry")
        _sub(e, "title", title)
        _sub(e, "id", f"urn:uuid:biblio-opds-{path}")
        _sub(e, "updated", _now())
        _sub(e, "content", subtitle, type="text")
        _sub(e, "link", rel="subsection", href=base + path, type=ACQ_TYPE)
    return _xml(feed)


def nav_feed(request, title, self_path, entries, feed_id) -> str:
    """entries: список (title, subtitle, path, entry_id)."""
    feed, base = _feed(request, title, feed_id, self_path, "navigation")
    for t, subtitle, path, eid in entries:
        e = _sub(feed, "entry")
        _sub(e, "title", t)
        _sub(e, "id", eid)
        _sub(e, "updated", _now())
        _sub(e, "content", subtitle, type="text")
        _sub(e, "link", rel="subsection", href=base + path, type=ACQ_TYPE)
    return _xml(feed)


def _book_entry(feed, base, book):
    e = _sub(feed, "entry")
    _sub(e, "title", book["title"])
    _sub(e, "id", f"urn:uuid:biblio-book-{book['id']}")
    _sub(e, "updated", _updated(book.get("timestamp")))
    for a in book.get("authors", []):
        ael = _sub(e, "author")
        _sub(ael, "name", a["name"])
    if book.get("language"):
        lang = ET.SubElement(e, f"{{{DC}}}language")
        lang.text = book["language"]
    if book.get("description"):
        _sub(e, "summary", _strip_html(book["description"])[:2000], type="text")
    if book.get("has_cover"):
        _sub(e, "link", rel="http://opds-spec.org/image",
             href=f"{base}/cover/{book['id']}", type="image/jpeg")
        _sub(e, "link", rel="http://opds-spec.org/image/thumbnail",
             href=f"{base}/cover/{book['id']}", type="image/jpeg")
    for f in book.get("formats", []):
        _sub(e, "link", rel="http://opds-spec.org/acquisition",
             href=f"{base}/download/{book['id']}/{f['format']}",
             type=MEDIA.get(f["format"], "application/octet-stream"))
    _sub(e, "link", rel="alternate", href=f"{base}/book/{book['id']}", type="text/html")
    return e


def acquisition_feed(request, title, feed_id, self_path, books, page=1, has_more=False) -> str:
    """books: список полных объектов книг (как calibre_db.get_book)."""
    feed, base = _feed(request, title, feed_id, self_path, "acquisition")

    def page_url(p):
        if "?" in self_path:
            return f"{self_path}&page={p}"
        return f"{self_path}?page={p}" if p > 1 else self_path

    if page > 1:
        _sub(feed, "link", rel="previous", href=base + page_url(page - 1), type=ACQ_TYPE)
    if has_more:
        _sub(feed, "link", rel="next", href=base + page_url(page + 1), type=ACQ_TYPE)
    for b in books:
        if b:
            _book_entry(feed, base, b)
    return _xml(feed)


def search_feed(request, q: str, books, page: int = 1, has_more: bool = False) -> str:
    if q:
        path = f"/opds/search?q={quote(q)}"
        return acquisition_feed(request, f"Поиск: {q}", "opds-search", path, books, page, has_more)
    return acquisition_feed(request, "Поиск", "opds-search", "/opds/search", [], 1, False)