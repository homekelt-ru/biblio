"""Biblio — свой аналог Calibre-Web. FastAPI + Jinja2 + Tailwind (тёмная тема)."""
import os

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import calibre_db

APP_NAME = os.environ.get("APP_NAME", "Biblio")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PER_PAGE = 24

app = FastAPI(title=APP_NAME)
app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))

NAV = [("Главная", "/"), ("Авторы", "/authors"), ("Серии", "/series"), ("Жанры", "/tags")]

FORMAT_COLORS = {
    "EPUB": "bg-emerald-500/15 text-emerald-400",
    "PDF": "bg-red-500/15 text-red-400",
    "MOBI": "bg-orange-500/15 text-orange-400",
    "AZW3": "bg-amber-500/15 text-amber-400",
    "FB2": "bg-sky-500/15 text-sky-400",
    "DJVU": "bg-lime-500/15 text-lime-400",
    "TXT": "bg-zinc-500/15 text-zinc-400",
    "CBZ": "bg-fuchsia-500/15 text-fuchsia-400",
}


def _filesize(n):
    n = float(n or 0)
    for unit in ("Б", "КБ", "МБ"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "Б" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} ГБ"


templates.env.filters["filesize"] = _filesize


def render(request: Request, name: str, active: str = "", **ctx):
    ctx.update(request=request, app_name=APP_NAME, nav=NAV, active=active,
               FORMAT_COLORS=FORMAT_COLORS)
    return templates.TemplateResponse(request, name, ctx)


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/")
def home(request: Request, page: int = 1):
    page = max(page, 1)
    rows = calibre_db.recent_books(PER_PAGE + 1, (page - 1) * PER_PAGE)
    has_more = len(rows) > PER_PAGE
    return render(request, "home.html", active="/", books=rows[:PER_PAGE],
                  stats=calibre_db.stats(), page=page, has_more=has_more)


@app.get("/search")
def search(request: Request, q: str = "", page: int = 1):
    page = max(page, 1)
    rows = calibre_db.search_books(q, PER_PAGE + 1, (page - 1) * PER_PAGE) if q else []
    has_more = len(rows) > PER_PAGE
    return render(request, "search.html", active="", q=q, books=rows[:PER_PAGE],
                  page=page, has_more=has_more)


@app.get("/book/{book_id}")
def book_page(request: Request, book_id: int):
    book = calibre_db.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Книга не найдена")
    return render(request, "book.html", book=book)


@app.get("/authors")
def authors_page(request: Request):
    return render(request, "authors.html", active="/authors",
                  authors=calibre_db.list_authors())


@app.get("/authors/{author_id}")
def author_page(request: Request, author_id: int):
    author = calibre_db.get_author(author_id)
    if not author:
        raise HTTPException(status_code=404, detail="Автор не найден")
    return render(request, "author.html", active="/authors", author=author,
                  books=calibre_db.books_by_author(author_id))


@app.get("/series")
def series_page(request: Request):
    return render(request, "series.html", active="/series",
                  series=calibre_db.list_series())


@app.get("/series/{series_id}")
def series_detail(request: Request, series_id: int):
    s = calibre_db.get_series(series_id)
    if not s:
        raise HTTPException(status_code=404, detail="Серия не найдена")
    return render(request, "series_detail.html", active="/series", series=s,
                  books=calibre_db.books_by_series(series_id))


@app.get("/tags")
def tags_page(request: Request):
    return render(request, "tags.html", active="/tags", tags=calibre_db.list_tags())


@app.get("/tags/{tag_id}")
def tag_detail(request: Request, tag_id: int):
    tag = calibre_db.get_tag(tag_id)
    if not tag:
        raise HTTPException(status_code=404, detail="Тег не найден")
    return render(request, "tags_detail.html", active="/tags", tag=tag,
                  books=calibre_db.books_by_tag(tag_id))


MEDIA_TYPES = {
    "EPUB": "application/epub+zip",
    "PDF": "application/pdf",
    "FB2": "application/x-fictionbook+xml",
    "MOBI": "application/x-mobipocket-ebook",
    "AZW3": "application/vnd.amazon.ebook",
    "DJVU": "image/vnd.djvu",
    "TXT": "text/plain; charset=utf-8",
    "CBZ": "application/vnd.comicbook+zip",
}


@app.get("/read/{book_id}")
def read_page(request: Request, book_id: int, fmt: str = ""):
    """Страница чтения: EPUB через epub.js, PDF через встроенный viewer."""
    book = calibre_db.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Книга не найдена")
    formats = sorted(f["format"] for f in book["formats"])
    if not fmt:
        fmt = "EPUB" if "EPUB" in formats else ("PDF" if "PDF" in formats else (formats[0] if formats else ""))
    fmt = fmt.upper()
    if fmt not in formats:
        raise HTTPException(status_code=404, detail="Формат не найден")
    return render(request, "read.html", book=book, fmt=fmt, formats=formats)


@app.get("/file/{book_id}/{fmt}")
def file_inline(book_id: int, fmt: str):
    """Файл книги inline (для ридера и iframe), без скачивания."""
    p = calibre_db.format_info(book_id, fmt)
    if not p:
        raise HTTPException(status_code=404, detail="Файл не найден")
    return FileResponse(p, media_type=MEDIA_TYPES.get(fmt.upper(), "application/octet-stream"))


@app.get("/cover/{book_id}")
def cover(book_id: int):
    p = calibre_db.cover_path(book_id)
    if not p:
        raise HTTPException(status_code=404, detail="Обложка не найдена")
    return FileResponse(p, headers={"Cache-Control": "public, max-age=86400"})


@app.get("/download/{book_id}/{fmt}")
def download(book_id: int, fmt: str):
    p = calibre_db.format_info(book_id, fmt)
    if not p:
        raise HTTPException(status_code=404, detail="Формат не найден")
    return FileResponse(p, filename=os.path.basename(p),
                        media_type="application/octet-stream")