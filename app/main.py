"""Biblio — свой аналог Calibre-Web. FastAPI + Jinja2 + Tailwind (тёмная тема)."""
import base64
import hmac
import os
import secrets
import time
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.background import BackgroundTask

from . import auth, backup, calibre_db, fb2, library_write, opds

APP_NAME = os.environ.get("APP_NAME", "Biblio")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PER_PAGE = 24

auth.init_db()

app = FastAPI(title=APP_NAME, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))

NAV = [("Главная", "/"), ("Авторы", "/authors"), ("Серии", "/series"), ("Жанры", "/tags")]


def nav_for(user):
    items = list(NAV)
    if user:
        items.append(("Полки", "/shelves"))
    return items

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


# ---------- авторизация / CSRF ----------

def current_user(request: Request):
    user = auth.session_user(request.cookies.get(auth.SESSION_COOKIE))
    if user:
        return user
    # HTTP Basic — для OPDS-клиентов и скриптов
    header = request.headers.get("authorization", "")
    if header.lower().startswith("basic "):
        try:
            raw = base64.b64decode(header[6:].strip()).decode("utf-8")
            username, _, password = raw.partition(":")
            row = auth.get_user_by_username(username.strip())
            if row and auth.verify_password(password, row["password_hash"]):
                return {"id": row["id"], "username": row["username"], "role": row["role"],
                        "csrf": "", "token": ""}
        except Exception:
            pass
    return None


def unauth(request: Request):
    """Нет входа: 401 с Basic-челленджем, если клиент просил авторизацию (OPDS), иначе редирект."""
    if request.headers.get("authorization"):
        return Response(status_code=401,
                        headers={"WWW-Authenticate": 'Basic realm="Biblio"'},
                        content="Требуется авторизация")
    return login_redirect(request)


def is_https(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    proto = request.headers.get("x-forwarded-proto", "")
    return proto.split(",")[0].strip().lower() == "https"


def set_session_cookie(resp, request: Request, token: str):
    resp.set_cookie(auth.SESSION_COOKIE, token, httponly=True, samesite="lax",
                    max_age=auth.SESSION_TTL, secure=is_https(request), path="/")


def login_redirect(request: Request):
    nxt = request.url.path
    if request.url.query:
        nxt += "?" + request.url.query
    return RedirectResponse("/login?next=" + quote(nxt, safe=""), status_code=303)


def safe_next(nxt: str) -> str:
    if (not nxt or not nxt.startswith("/") or nxt.startswith("//") or "://" in nxt
            or "\\" in nxt or any(ord(c) < 32 for c in nxt)):
        return "/"
    return nxt


def _user_csrf(user):
    return user.get("csrf") if user else None


def check_csrf(request: Request, user, form_csrf: str) -> bool:
    expected = _user_csrf(user) or request.cookies.get(auth.CSRF_COOKIE)
    if not expected or not form_csrf:
        return False
    return hmac.compare_digest(str(expected).encode("utf-8"), str(form_csrf).encode("utf-8"))


def render(request: Request, name: str, active: str = "", **ctx):
    user = current_user(request)
    set_csrf_cookie = False
    csrf = _user_csrf(user)
    if not csrf:
        csrf = request.cookies.get(auth.CSRF_COOKIE)
        if not csrf:
            csrf = secrets.token_urlsafe(24)
            set_csrf_cookie = True
    ctx.update(request=request, app_name=APP_NAME, nav=nav_for(user), active=active,
               FORMAT_COLORS=FORMAT_COLORS, user=user, csrf=csrf,
               registration_enabled=auth.registration_enabled(),
               public_access=auth.public_access())
    resp = templates.TemplateResponse(request, name, ctx)
    if set_csrf_cookie:
        resp.set_cookie(auth.CSRF_COOKIE, csrf, httponly=True, samesite="lax",
                        max_age=30 * 24 * 3600, secure=is_https(request), path="/")
    return resp


def require_admin(request: Request):
    """(user, None) или (None, ответ-редирект)."""
    user = current_user(request)
    if not user:
        return None, login_redirect(request)
    if user["role"] != "admin":
        return None, RedirectResponse("/", status_code=303)
    return user, None


def _admin_redirect(msg: str = "", err: str = ""):
    if err:
        return RedirectResponse("/admin?err=" + quote(err), status_code=303)
    return RedirectResponse("/admin?msg=" + quote(msg), status_code=303)


@app.get("/health")
def health():
    return {"ok": True}


# ---------- вход / выход / регистрация / профиль ----------

@app.get("/login")
def login_page(request: Request, next: str = "/"):
    if current_user(request):
        return RedirectResponse("/", status_code=303)
    return render(request, "login.html", next=safe_next(next), error=None, username="")


@app.post("/login")
def login_submit(request: Request, username: str = Form(""), password: str = Form(""),
                 csrf: str = Form(""), next: str = Form("/")):
    nxt = safe_next(next)
    username = username.strip()
    if not check_csrf(request, None, csrf):
        return render(request, "login.html", next=nxt, username=username,
                      error="Сессия устарела, попробуйте ещё раз.")
    row = auth.get_user_by_username(username)
    if not row or not auth.verify_password(password, row["password_hash"]):
        time.sleep(0.5)  # замедляем перебор паролей
        return render(request, "login.html", next=nxt, username=username,
                      error="Неверное имя пользователя или пароль.")
    token = auth.create_session(row["id"])
    resp = RedirectResponse(nxt, status_code=303)
    set_session_cookie(resp, request, token)
    return resp


@app.post("/logout")
def logout(request: Request, csrf: str = Form("")):
    user = current_user(request)
    if user and check_csrf(request, user, csrf):
        auth.delete_session(user["token"])
        resp = RedirectResponse("/", status_code=303)
        resp.delete_cookie(auth.SESSION_COOKIE)
        return resp
    return RedirectResponse("/", status_code=303)


@app.get("/register")
def register_page(request: Request):
    if not auth.registration_enabled():
        raise HTTPException(status_code=404, detail="Регистрация отключена")
    if current_user(request):
        return RedirectResponse("/", status_code=303)
    return render(request, "register.html", error=None, username="")


@app.post("/register")
def register_submit(request: Request, username: str = Form(""), password: str = Form(""),
                    password2: str = Form(""), csrf: str = Form("")):
    if not auth.registration_enabled():
        raise HTTPException(status_code=404, detail="Регистрация отключена")
    username = username.strip()
    error = None
    if not check_csrf(request, None, csrf):
        error = "Сессия устарела, попробуйте ещё раз."
    elif not (3 <= len(username) <= 32) or any(ch.isspace() for ch in username):
        error = "Имя: от 3 до 32 символов, без пробелов."
    elif len(password) < 6:
        error = "Пароль: минимум 6 символов."
    elif password != password2:
        error = "Пароли не совпадают."
    elif auth.get_user_by_username(username):
        error = "Такое имя уже занято."
    if error:
        return render(request, "register.html", error=error, username=username)
    uid = auth.create_user(username, password, "user")
    token = auth.create_session(uid)
    resp = RedirectResponse("/", status_code=303)
    set_session_cookie(resp, request, token)
    return resp


@app.get("/account")
def account_page(request: Request, msg: str = ""):
    user = current_user(request)
    if not user:
        return login_redirect(request)
    return render(request, "account.html", msg=msg or None, error=None)


@app.post("/account")
def account_submit(request: Request, current_password: str = Form(""),
                   new_password: str = Form(""), new_password2: str = Form(""),
                   csrf: str = Form("")):
    user = current_user(request)
    if not user:
        return login_redirect(request)
    error = msg = None
    if not check_csrf(request, user, csrf):
        error = "Сессия устарела, попробуйте ещё раз."
    else:
        row = auth.get_user_by_username(user["username"])
        if not row or not auth.verify_password(current_password, row["password_hash"]):
            error = "Текущий пароль неверен."
        elif len(new_password) < 6:
            error = "Новый пароль: минимум 6 символов."
        elif new_password != new_password2:
            error = "Новые пароли не совпадают."
        else:
            auth.set_password(user["id"], new_password)
            auth.delete_user_sessions(user["id"], keep_token=user["token"])
            msg = "Пароль изменён."
    return render(request, "account.html", msg=msg, error=error)


# ---------- админка ----------

@app.get("/admin")
def admin_page(request: Request, msg: str = "", err: str = ""):
    user, resp = require_admin(request)
    if resp:
        return resp
    return render(request, "admin.html", users=auth.list_users(),
                  msg=msg or None, err=err or None)


@app.post("/admin/users/add")
def admin_add_user(request: Request, username: str = Form(""), password: str = Form(""),
                   role: str = Form("user"), csrf: str = Form("")):
    user, resp = require_admin(request)
    if resp:
        return resp
    if not check_csrf(request, user, csrf):
        return _admin_redirect(err="Сессия устарела, попробуйте ещё раз.")
    username = username.strip()
    if not (3 <= len(username) <= 32) or any(ch.isspace() for ch in username):
        return _admin_redirect(err="Имя: от 3 до 32 символов, без пробелов.")
    if len(password) < 6:
        return _admin_redirect(err="Пароль: минимум 6 символов.")
    if auth.get_user_by_username(username):
        return _admin_redirect(err="Такое имя уже занято.")
    auth.create_user(username, password, role if role in auth.ROLES else "user")
    return _admin_redirect(msg=f"Пользователь {username} добавлен.")


@app.post("/admin/users/{user_id}/role")
def admin_user_role(request: Request, user_id: int, role: str = Form("user"),
                    csrf: str = Form("")):
    user, resp = require_admin(request)
    if resp:
        return resp
    if not check_csrf(request, user, csrf):
        return _admin_redirect(err="Сессия устарела, попробуйте ещё раз.")
    target = auth.get_user(user_id)
    if not target:
        return _admin_redirect(err="Пользователь не найден.")
    if role not in auth.ROLES:
        return _admin_redirect(err="Некорректная роль.")
    if target["role"] == "admin" and role != "admin" and auth.count_admins() <= 1:
        return _admin_redirect(err="Нельзя снять роль с последнего администратора.")
    auth.set_role(user_id, role)
    return _admin_redirect(msg=f"Роль пользователя {target['username']} изменена.")


@app.post("/admin/users/{user_id}/password")
def admin_user_password(request: Request, user_id: int, password: str = Form(""),
                        csrf: str = Form("")):
    user, resp = require_admin(request)
    if resp:
        return resp
    if not check_csrf(request, user, csrf):
        return _admin_redirect(err="Сессия устарела, попробуйте ещё раз.")
    target = auth.get_user(user_id)
    if not target:
        return _admin_redirect(err="Пользователь не найден.")
    if len(password) < 6:
        return _admin_redirect(err="Пароль: минимум 6 символов.")
    auth.set_password(user_id, password)
    if user_id != user["id"]:
        auth.delete_user_sessions(user_id)
    return _admin_redirect(msg=f"Пароль пользователя {target['username']} изменён.")


@app.post("/admin/users/{user_id}/delete")
def admin_user_delete(request: Request, user_id: int, csrf: str = Form("")):
    user, resp = require_admin(request)
    if resp:
        return resp
    if not check_csrf(request, user, csrf):
        return _admin_redirect(err="Сессия устарела, попробуйте ещё раз.")
    target = auth.get_user(user_id)
    if not target:
        return _admin_redirect(err="Пользователь не найден.")
    if user_id == user["id"]:
        return _admin_redirect(err="Нельзя удалить собственную учётную запись.")
    if target["role"] == "admin" and auth.count_admins() <= 1:
        return _admin_redirect(err="Нельзя удалить последнего администратора.")
    auth.delete_user(user_id)
    return _admin_redirect(msg=f"Пользователь {target['username']} удалён.")


@app.post("/admin/settings")
def admin_settings(request: Request, csrf: str = Form(""), registration_enabled: str = Form(""),
                   public_access: str = Form("")):
    user, resp = require_admin(request)
    if resp:
        return resp
    if not check_csrf(request, user, csrf):
        return _admin_redirect(err="Сессия устарела, попробуйте ещё раз.")
    auth.set_setting("registration_enabled", "1" if registration_enabled == "1" else "0")
    auth.set_setting("public_access", "1" if public_access == "1" else "0")
    return _admin_redirect(msg="Настройки сохранены.")


def _cleanup_dir(path: str):
    import shutil
    shutil.rmtree(path, ignore_errors=True)


@app.get("/admin/backup")
def admin_backup(request: Request):
    """Скачать бэкап: tar.gz с app.db (пользователи/настройки/полки) и metadata.db."""
    user, resp = require_admin(request)
    if resp:
        return resp
    path, name = backup.make_backup_archive()
    return FileResponse(path, filename=name, media_type="application/gzip",
                        background=BackgroundTask(_cleanup_dir, os.path.dirname(path)))


# ---------- библиотека ----------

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
def book_page(request: Request, book_id: int, msg: str = ""):
    book = calibre_db.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Книга не найдена")
    user = current_user(request)
    my_shelves, book_shelf_ids = [], set()
    if user:
        my_shelves = auth.list_shelves(user["id"])
        book_shelf_ids = auth.user_shelf_book_ids(user["id"], book_id)
    convert_targets = []
    if user and user["role"] == "admin" and book["formats"] and library_write.ebook_convert_bin():
        have = {f["format"] for f in book["formats"]}
        convert_targets = [t for t in ("EPUB", "PDF") if t not in have]
    can_read = bool(user) or auth.public_access()
    return render(request, "book.html", book=book, msg=msg or None,
                  my_shelves=my_shelves, book_shelf_ids=book_shelf_ids,
                  convert_targets=convert_targets, can_read=can_read)


# ---------- загрузка книги и редактирование метаданных (админ) ----------

@app.get("/upload")
def upload_page(request: Request):
    user, resp = require_admin(request)
    if resp:
        return resp
    return render(request, "upload.html", err=None)


@app.post("/upload")
def upload_submit(request: Request, file: UploadFile = File(...), title: str = Form(""),
                  author: str = Form(""), csrf: str = Form("")):
    user, resp = require_admin(request)
    if resp:
        return resp
    if not check_csrf(request, user, csrf):
        return render(request, "upload.html", err="Сессия устарела, попробуйте ещё раз.")
    try:
        bid = library_write.add_book(file.file, file.filename or "book.epub", title, author)
    except ValueError as e:
        return render(request, "upload.html", err=str(e))
    except Exception as e:
        return render(request, "upload.html", err=f"Не удалось сохранить книгу: {e}")
    return RedirectResponse(f"/book/{bid}?msg=" + quote("Книга загружена."), status_code=303)


@app.get("/book/{book_id}/edit")
def edit_page(request: Request, book_id: int):
    user, resp = require_admin(request)
    if resp:
        return resp
    book = calibre_db.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Книга не найдена")
    return render(request, "edit.html", book=book, err=None)


@app.post("/book/{book_id}/edit")
def edit_submit(request: Request, book_id: int, title: str = Form(""), authors: str = Form(""),
                series: str = Form(""), series_index: str = Form(""), tags: str = Form(""),
                description: str = Form(""), publisher: str = Form(""), language: str = Form(""),
                year: str = Form(""), csrf: str = Form("")):
    user, resp = require_admin(request)
    if resp:
        return resp
    book = calibre_db.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Книга не найдена")
    if not check_csrf(request, user, csrf):
        return render(request, "edit.html", book=book, err="Сессия устарела, попробуйте ещё раз.")
    try:
        library_write.update_book(
            book_id, title=title,
            authors=[a.strip() for a in authors.split(",")],
            series=series, series_index=series_index,
            tags=[t.strip() for t in tags.split(",")],
            description=description, publisher=publisher, language=language, year=year)
    except ValueError as e:
        return render(request, "edit.html", book=book, err=str(e))
    return RedirectResponse(f"/book/{book_id}?msg=" + quote("Метаданные сохранены."),
                            status_code=303)


# ---------- полки (личные коллекции пользователя) ----------

def _shelves_err(msg: str):
    return RedirectResponse("/shelves?err=" + quote(msg), status_code=303)


@app.get("/shelves")
def shelves_page(request: Request, msg: str = "", err: str = ""):
    user = current_user(request)
    if not user:
        return login_redirect(request)
    return render(request, "shelves.html", active="/shelves",
                  shelves=auth.list_shelves(user["id"]),
                  msg=msg or None, err=err or None)


@app.post("/shelves/create")
def shelf_create(request: Request, name: str = Form(""), csrf: str = Form("")):
    user = current_user(request)
    if not user:
        return login_redirect(request)
    if not check_csrf(request, user, csrf):
        return _shelves_err("Сессия устарела, попробуйте ещё раз.")
    name = name.strip()
    if not name or len(name) > 64:
        return _shelves_err("Название полки: от 1 до 64 символов.")
    auth.create_shelf(user["id"], name)
    return RedirectResponse("/shelves?msg=" + quote("Полка создана."), status_code=303)


@app.post("/shelves/{shelf_id}/delete")
def shelf_delete(request: Request, shelf_id: int, csrf: str = Form("")):
    user = current_user(request)
    if not user:
        return login_redirect(request)
    shelf = auth.get_shelf(shelf_id)
    if not shelf or shelf["user_id"] != user["id"]:
        raise HTTPException(status_code=404, detail="Полка не найдена")
    if check_csrf(request, user, csrf):
        auth.delete_shelf(shelf_id)
    return RedirectResponse("/shelves", status_code=303)


@app.get("/shelves/{shelf_id}")
def shelf_page(request: Request, shelf_id: int):
    user = current_user(request)
    if not user:
        return login_redirect(request)
    shelf = auth.get_shelf(shelf_id)
    if not shelf or shelf["user_id"] != user["id"]:
        raise HTTPException(status_code=404, detail="Полка не найдена")
    books = calibre_db.books_by_ids(auth.shelf_book_ids(shelf_id))
    return render(request, "shelf.html", active="/shelves", shelf=shelf, books=books)


@app.post("/shelves/{shelf_id}/toggle")
def shelf_toggle(request: Request, shelf_id: int, book_id: int = Form(...),
                 csrf: str = Form("")):
    user = current_user(request)
    if not user:
        return login_redirect(request)
    shelf = auth.get_shelf(shelf_id)
    if not shelf or shelf["user_id"] != user["id"]:
        raise HTTPException(status_code=404, detail="Полка не найдена")
    if check_csrf(request, user, csrf):
        auth.toggle_shelf_book(shelf_id, book_id)
    return RedirectResponse(f"/book/{book_id}", status_code=303)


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
    """Страница чтения: EPUB через epub.js, PDF через встроенный viewer. Только для вошедших."""
    user = current_user(request)
    if not user and not auth.public_access():
        return unauth(request)
    book = calibre_db.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Книга не найдена")
    formats = sorted(f["format"] for f in book["formats"])
    fmt = fmt.upper()
    if not fmt:
        for candidate in ("EPUB", "PDF", "FB2"):
            if candidate in formats:
                fmt = candidate
                break
        else:
            fmt = formats[0] if formats else ""
    if fmt not in formats:
        raise HTTPException(status_code=404, detail="Формат не найден")
    return render(request, "read.html", book=book, fmt=fmt, formats=formats)


@app.get("/file/{book_id}/{fmt}")
def file_inline(request: Request, book_id: int, fmt: str):
    """Файл книги inline (для ридера и iframe), без скачивания. Только для вошедших."""
    user = current_user(request)
    if not user and not auth.public_access():
        return unauth(request)
    p = calibre_db.format_info(book_id, fmt)
    if not p:
        raise HTTPException(status_code=404, detail="Файл не найден")
    if fmt.upper() == "FB2" and request.query_params.get("epub") == "1":
        # FB2 → EPUB на лету, чтобы читать его тем же epub.js-ридером
        try:
            with open(p, "rb") as f:
                raw = f.read()
            data = fb2.fb2_to_epub(raw)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        return Response(content=data, media_type="application/epub+zip")
    return FileResponse(p, media_type=MEDIA_TYPES.get(fmt.upper(), "application/octet-stream"))


@app.get("/cover/{book_id}")
def cover(book_id: int):
    p = calibre_db.cover_path(book_id)
    if not p:
        raise HTTPException(status_code=404, detail="Обложка не найдена")
    return FileResponse(p, headers={"Cache-Control": "public, max-age=86400"})


@app.get("/download/{book_id}/{fmt}")
def download(request: Request, book_id: int, fmt: str):
    user = current_user(request)
    if not user and not auth.public_access():
        return unauth(request)
    p = calibre_db.format_info(book_id, fmt)
    if not p:
        raise HTTPException(status_code=404, detail="Формат не найден")
    return FileResponse(p, filename=os.path.basename(p),
                        media_type="application/octet-stream")


# ---------- OPDS-каталог (для ридеров) ----------

@app.get("/opds")
def opds_root(request: Request):
    return Response(content=opds.navigation_feed(request), media_type=opds.NAV_TYPE)


@app.get("/opds/books")
def opds_books(request: Request, page: int = 1):
    page = max(page, 1)
    rows = calibre_db.recent_books(PER_PAGE + 1, (page - 1) * PER_PAGE)
    has_more = len(rows) > PER_PAGE
    books = [calibre_db.get_book(r["id"]) for r in rows[:PER_PAGE]]
    return Response(content=opds.acquisition_feed(request, "Все книги", "opds-books",
                                                  "/opds/books", books, page, has_more),
                    media_type=opds.ACQ_TYPE)


@app.get("/opds/search")
def opds_search(request: Request, q: str = "", page: int = 1):
    page = max(page, 1)
    if not q:
        return Response(content=opds.search_feed(request, "", [], 1, False),
                        media_type=opds.ACQ_TYPE)
    rows = calibre_db.search_books(q, PER_PAGE + 1, (page - 1) * PER_PAGE)
    has_more = len(rows) > PER_PAGE
    books = [calibre_db.get_book(r["id"]) for r in rows[:PER_PAGE]]
    return Response(content=opds.search_feed(request, q, books, page, has_more),
                    media_type=opds.ACQ_TYPE)


@app.get("/opds/authors")
def opds_authors(request: Request):
    entries = [(a["name"], f"{a['cnt']} книг(а)", f"/opds/authors/{a['id']}",
                f"urn:uuid:biblio-opds-author-{a['id']}") for a in calibre_db.list_authors()]
    return Response(content=opds.nav_feed(request, "Авторы", "/opds/authors", entries,
                                          "opds-authors"),
                    media_type=opds.NAV_TYPE)


@app.get("/opds/authors/{author_id}")
def opds_author(request: Request, author_id: int):
    author = calibre_db.get_author(author_id)
    if not author:
        raise HTTPException(status_code=404, detail="Автор не найден")
    books = [calibre_db.get_book(r["id"]) for r in calibre_db.books_by_author(author_id)]
    return Response(content=opds.acquisition_feed(request, author["name"],
                                                  f"opds-author-{author_id}",
                                                  f"/opds/authors/{author_id}", books),
                    media_type=opds.ACQ_TYPE)


@app.get("/opds/series")
def opds_series(request: Request):
    entries = [(s["name"], f"{s['cnt']} книг(а)", f"/opds/series/{s['id']}",
                f"urn:uuid:biblio-opds-series-{s['id']}") for s in calibre_db.list_series()]
    return Response(content=opds.nav_feed(request, "Серии", "/opds/series", entries,
                                          "opds-series"),
                    media_type=opds.NAV_TYPE)


@app.get("/opds/series/{series_id}")
def opds_series_books(request: Request, series_id: int):
    s = calibre_db.get_series(series_id)
    if not s:
        raise HTTPException(status_code=404, detail="Серия не найдена")
    books = [calibre_db.get_book(r["id"]) for r in calibre_db.books_by_series(series_id)]
    return Response(content=opds.acquisition_feed(request, s["name"],
                                                  f"opds-series-{series_id}",
                                                  f"/opds/series/{series_id}", books),
                    media_type=opds.ACQ_TYPE)


# ---------- конвертация (Calibre ebook-convert) ----------

@app.post("/book/{book_id}/convert")
def convert_submit(request: Request, book_id: int, target: str = Form("EPUB"),
                   csrf: str = Form("")):
    user, resp = require_admin(request)
    if resp:
        return resp
    if not check_csrf(request, user, csrf):
        return RedirectResponse(f"/book/{book_id}?msg=" + quote("Сессия устарела, попробуйте ещё раз."),
                                status_code=303)
    try:
        library_write.convert_book(book_id, target)
        msg = f"Готово: добавлен формат {target.upper()}."
    except ValueError as e:
        msg = str(e)
    return RedirectResponse(f"/book/{book_id}?msg=" + quote(msg), status_code=303)