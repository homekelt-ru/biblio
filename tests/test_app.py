import base64
import io
import tarfile
import zipfile

from conftest import csrf_from


def basic(user, password):
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


def test_health(app_client):
    r = app_client.get("/health")
    assert r.status_code == 200 and r.json() == {"ok": True}


def test_guest_can_browse_but_not_read(app_client):
    c = app_client
    r = c.get("/")
    assert r.status_code == 200
    assert "Путешествие к звёздам" in r.text and "Войти" in r.text
    book = c.get("/book/1")
    assert book.status_code == 200 and "Войдите, чтобы читать" in book.text
    assert c.get("/book/999").status_code == 404
    assert c.get("/authors").status_code == 200
    assert c.get("/authors/1").status_code == 200
    assert c.get("/series").status_code == 200
    assert c.get("/tags").status_code == 200
    assert "Путешествие" in c.get("/search", params={"q": "Путешествие"}).text
    for url in ("/read/1", "/download/1/EPUB", "/file/1/EPUB", "/admin", "/upload", "/shelves"):
        r = c.get(url)
        assert r.status_code == 303, url
        assert r.headers["location"].startswith("/login"), url


def test_login_and_logout(app_client):
    c = app_client
    r = c.login("admin", "wrong")
    assert r.status_code == 200 and "Неверное имя пользователя" in r.text
    r = c.login("admin", "admin123")
    assert r.status_code == 303 and r.headers["location"] == "/"
    home = c.get("/")
    assert "Админка" in home.text and "Загрузить книгу" in home.text
    r = c.logout()
    assert r.status_code == 303
    assert c.get("/admin").status_code == 303


def test_login_requires_csrf(app_client):
    c = app_client
    r = c.post("/login", data={"username": "admin", "password": "admin123",
                               "csrf": "bad", "next": "/"})
    assert r.status_code == 200 and "Сессия устарела" in r.text
    assert c.get("/admin").status_code == 303


def test_login_blocks_open_redirect(app_client):
    c = app_client
    r = c.login("admin", "admin123", nxt="//evil.example")
    assert r.status_code == 303 and r.headers["location"] == "/"


def test_logged_in_read_and_download(app_client):
    c = app_client
    assert c.login("admin", "admin123").status_code == 303
    assert c.get("/read/1").status_code == 200
    assert c.get("/file/1/EPUB").status_code == 200
    r = c.get("/download/1/EPUB")
    assert r.status_code == 200 and b"dummy" in r.content
    assert "attachment" in r.headers.get("content-disposition", "")
    assert c.get("/cover/1").status_code == 404  # обложки в тестовой библиотеке нет


def test_admin_add_user_and_roles(app_client):
    c = app_client
    c.login("admin", "admin123")
    token = c.csrf("/admin")
    r = c.post("/admin/users/add", data={"username": "reader", "password": "secret1",
                                          "role": "user", "csrf": token})
    assert r.status_code == 303 and "msg=" in r.headers["location"]
    assert "reader" in c.get("/admin").text

    r = c.post("/admin/users/add", data={"username": "reader2", "password": "123",
                                          "role": "user", "csrf": token})
    assert r.status_code == 303 and "err=" in r.headers["location"]
    r = c.post("/admin/users/add", data={"username": "reader", "password": "secret1",
                                          "role": "user", "csrf": token})
    assert "err=" in r.headers["location"]

    reader = c.new_client()
    assert reader.login("reader", "secret1").status_code == 303
    assert reader.get("/read/1").status_code == 200
    assert reader.get("/download/1/EPUB").status_code == 200
    assert reader.get("/admin").status_code == 303
    assert reader.get("/upload").status_code == 303
    assert reader.get("/book/1/edit").status_code == 303


def test_admin_protections(app_client):
    c = app_client
    c.login("admin", "admin123")
    token = c.csrf("/admin")
    r = c.post("/admin/users/1/delete", data={"csrf": token})
    assert "err=" in r.headers["location"]
    r = c.post("/admin/users/1/role", data={"role": "user", "csrf": token})
    assert "err=" in r.headers["location"]
    r = c.post("/admin/users/add", data={"username": "nocsrf", "password": "secret1",
                                          "role": "user", "csrf": "bad"})
    assert "err=" in r.headers["location"]
    assert "nocsrf" not in c.get("/admin").text


def test_admin_reset_password_and_delete(app_client):
    c = app_client
    c.login("admin", "admin123")
    token = c.csrf("/admin")
    c.post("/admin/users/add", data={"username": "reader", "password": "secret1",
                                      "role": "user", "csrf": token})
    reader = c.new_client()
    assert reader.login("reader", "secret1").status_code == 303

    r = c.post("/admin/users/2/password", data={"password": "newpass1", "csrf": token})
    assert r.status_code == 303
    bad = c.new_client().login("reader", "secret1")
    assert bad.status_code == 200 and "Неверное имя" in bad.text
    assert c.new_client().login("reader", "newpass1").status_code == 303
    # старые сессии сброшены
    assert reader.get("/read/1").status_code == 303

    r = c.post("/admin/users/2/delete", data={"csrf": token})
    assert "msg=" in r.headers["location"]
    assert "reader" not in c.get("/admin").text


def test_account_change_password(app_client):
    c = app_client
    c.login("admin", "admin123")
    token = c.csrf("/admin")
    c.post("/admin/users/add", data={"username": "reader", "password": "secret1",
                                      "role": "user", "csrf": token})
    r = c.new_client()
    assert r.login("reader", "secret1").status_code == 303
    t = r.csrf("/account")
    bad = r.post("/account", data={"current_password": "wrong", "new_password": "newpass1",
                                   "new_password2": "newpass1", "csrf": t})
    assert bad.status_code == 200 and "Текущий пароль неверен" in bad.text
    ok = r.post("/account", data={"current_password": "secret1", "new_password": "newpass1",
                                  "new_password2": "newpass1", "csrf": t})
    assert ok.status_code == 200 and "Пароль изменён" in ok.text
    assert c.new_client().login("reader", "newpass1").status_code == 303


def test_password_change_invalidates_other_sessions(app_client):
    c = app_client
    c.login("admin", "admin123")
    token = c.csrf("/admin")
    c.post("/admin/users/add", data={"username": "reader", "password": "secret1",
                                      "role": "user", "csrf": token})
    s1, s2 = c.new_client(), c.new_client()
    s1.login("reader", "secret1")
    s2.login("reader", "secret1")
    assert s1.get("/read/1").status_code == 200
    assert s2.get("/read/1").status_code == 200
    t = s1.csrf("/account")
    r = s1.post("/account", data={"current_password": "secret1", "new_password": "newpass1",
                                  "new_password2": "newpass1", "csrf": t})
    assert r.status_code == 200 and "Пароль изменён" in r.text
    assert s1.get("/read/1").status_code == 200   # текущая сессия жива
    assert s2.get("/read/1").status_code == 303   # остальные сессии сброшены


def test_csrf_non_ascii_rejected(app_client):
    c = app_client
    r = c.post("/login", data={"username": "admin", "password": "admin123",
                               "csrf": "привет", "next": "/"})
    assert r.status_code == 200 and "Сессия устарела" in r.text


def test_registration_flow(app_client):
    c = app_client
    assert c.get("/register").status_code == 404
    c.login("admin", "admin123")
    token = c.csrf("/admin")
    c.post("/admin/settings", data={"registration_enabled": "1", "csrf": token})

    g = c.new_client()
    r = g.get("/register")
    assert r.status_code == 200
    reg_csrf = csrf_from(r.text)
    r = g.post("/register", data={"username": "newuser", "password": "pass1234",
                                  "password2": "pass1234", "csrf": reg_csrf})
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert g.get("/read/1").status_code == 200

    g2 = c.new_client()
    rc = csrf_from(g2.get("/register").text)
    r = g2.post("/register", data={"username": "newuser", "password": "pass1234",
                                   "password2": "pass1234", "csrf": rc})
    assert r.status_code == 200 and "занято" in r.text


def test_upload_and_edit_metadata(app_client):
    c = app_client
    c.login("admin", "admin123")
    token = c.csrf("/admin")
    r = c.post("/upload", data={"csrf": token, "title": "Новая книга", "author": "Новый Автор"},
               files={"file": ("new.epub", b"PKdummy", "application/epub+zip")})
    assert r.status_code == 303 and r.headers["location"].startswith("/book/3")
    assert (c.lib / "Новый Автор" / "Новая книга (3)" / "Новая книга.epub").is_file()
    book = c.get("/book/3")
    assert book.status_code == 200 and "Новая книга" in book.text and "Новый Автор" in book.text

    r = c.post("/upload", data={"csrf": token},
               files={"file": ("evil.exe", b"x", "application/octet-stream")})
    assert r.status_code == 200 and "Неподдерживаемый формат" in r.text

    r = c.post("/book/3/edit", data={
        "csrf": token, "title": "Переименованная", "authors": "Автор Один, Автор Два",
        "series": "Серия", "series_index": "2", "tags": "тег1, тег2",
        "description": "<p>Текст</p>", "publisher": "Издатель", "language": "rus", "year": "2020"})
    assert r.status_code == 303
    page = c.get("/book/3").text
    for needle in ("Переименованная", "Автор Один", "Автор Два", "Серия", "№2",
                   "тег1", "Издатель", "Текст", "2020"):
        assert needle in page, needle


def test_shelves(app_client):
    c = app_client
    c.login("admin", "admin123")
    token = c.csrf("/admin")
    c.post("/admin/users/add", data={"username": "reader", "password": "secret1",
                                      "role": "user", "csrf": token})
    r = c.new_client()
    r.login("reader", "secret1")
    t = r.csrf("/shelves")
    resp = r.post("/shelves/create", data={"name": "Прочитать", "csrf": t})
    assert resp.status_code == 303 and "msg=" in resp.headers["location"]
    assert "Прочитать" in r.get("/shelves").text
    resp = r.post("/shelves/1/toggle", data={"book_id": "1", "csrf": t})
    assert resp.status_code == 303
    assert "Путешествие к звёздам" in r.get("/shelves/1").text
    assert "✓ Прочитать" in r.get("/book/1").text
    assert c.get("/shelves/1").status_code == 404  # чужая полка
    r.post("/shelves/1/toggle", data={"book_id": "1", "csrf": t})
    assert "На полке пока нет книг" in r.get("/shelves/1").text
    r.post("/shelves/1/delete", data={"csrf": t})
    assert "Полок пока нет" in r.get("/shelves").text


def test_opds_and_basic_auth(app_client):
    c = app_client
    r = c.get("/opds")
    assert r.status_code == 200
    assert "opds-catalog" in r.headers["content-type"] and "Все книги" in r.text
    r = c.get("/opds/books")
    assert r.status_code == 200 and "/download/1/EPUB" in r.text
    authors = c.get("/opds/authors")
    assert authors.status_code == 200 and "/opds/authors/1" in authors.text
    assert "Путешествие" in c.get("/opds/authors/1").text
    assert c.get("/opds/series").status_code == 200
    assert "Путешествие" in c.get("/opds/search", params={"q": "Путешествие"}).text

    ok = c.get("/download/1/EPUB", headers={"Authorization": basic("admin", "admin123")})
    assert ok.status_code == 200
    bad = c.get("/download/1/EPUB", headers={"Authorization": basic("admin", "wrong")})
    assert bad.status_code == 401 and "Basic" in bad.headers.get("www-authenticate", "")
    assert c.get("/download/1/EPUB").status_code == 303


def test_admin_backup_archive(app_client):
    c = app_client
    c.login("admin", "admin123")
    r = c.get("/admin/backup")
    assert r.status_code == 200
    names = tarfile.open(fileobj=io.BytesIO(r.content), mode="r:gz").getnames()
    assert "app.db" in names and "metadata.db" in names
    # гостю бэкап недоступен
    assert c.new_client().get("/admin/backup").status_code == 303


def test_convert_button_hidden_without_calibre(app_client):
    c = app_client
    c.login("admin", "admin123")
    assert "Конвертировать в" not in c.get("/book/2").text


def test_fb2_reader_and_epub_conversion(app_client):
    c = app_client
    c.login("admin", "admin123")
    r = c.get("/read/2")
    assert r.status_code == 200
    assert 'id="viewer"' in r.text and "epub.min.js" in r.text
    assert "/file/2/FB2?epub=1" in r.text

    r = c.get("/file/2/FB2", params={"epub": "1"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/epub+zip")
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    assert names[0] == "mimetype" and z.read("mimetype") == b"application/epub+zip"
    xhtml = " ".join(z.read(n).decode("utf-8") for n in names if n.endswith(".xhtml"))
    assert "Первый абзац" in xhtml and "Глава 1" in xhtml
    opf = z.read("OEBPS/content.opf").decode("utf-8")
    assert "Тёмная материя" in opf and "Иван Петров" in opf

    r = c.get("/download/2/FB2")
    assert r.status_code == 200 and b"FictionBook" in r.content
    assert "Читать FB2" in c.get("/book/2").text


def test_public_access_setting(app_client):
    c = app_client
    assert c.get("/read/1").status_code == 303
    assert "Войдите, чтобы читать" in c.get("/book/1").text

    c.login("admin", "admin123")
    token = c.csrf("/admin")
    r = c.post("/admin/settings", data={"public_access": "1", "csrf": token})
    assert r.status_code == 303

    guest = c.new_client()
    assert guest.get("/read/1").status_code == 200
    assert guest.get("/file/1/EPUB").status_code == 200
    assert guest.get("/download/1/EPUB").status_code == 200
    page = guest.get("/book/1").text
    assert "Читать EPUB" in page and "Войдите, чтобы читать" not in page

    c.post("/admin/settings", data={"csrf": token})
    assert guest.get("/read/1").status_code == 303


def test_search_case_insensitive_cyrillic(app_client):
    c = app_client
    assert "Путешествие к звёздам" in c.get("/search", params={"q": "путешествие"}).text
    assert "Путешествие к звёздам" in c.get("/search", params={"q": "петров"}).text
    assert c.get("/search", params={"q": "%"}).status_code == 200


def test_login_blocks_backslash_redirect(app_client):
    c = app_client
    r = c.login("admin", "admin123", nxt="/\\evil.example")
    assert r.status_code == 303 and r.headers["location"] == "/"


def test_convert_refuses_existing_format(app_client, tmp_path, monkeypatch):
    from urllib.parse import unquote

    c = app_client
    stub = tmp_path / "ebook-convert"
    stub.write_text('#!/bin/sh\ncp -- "$1" "$2"\n')
    stub.chmod(0o755)
    monkeypatch.setenv("EBOOK_CONVERT", str(stub))
    c.login("admin", "admin123")
    token = c.csrf("/admin")

    r = c.post("/book/2/convert", data={"target": "EPUB", "csrf": token})
    assert r.status_code == 303 and "msg=" in r.headers["location"]
    assert "Читать EPUB" in c.get("/book/2").text

    epub = c.lib / "Иван Петров" / "Тёмная материя (2)" / "Тёмная материя.epub"
    assert epub.is_file()
    before = epub.read_bytes()
    r = c.post("/book/2/convert", data={"target": "EPUB", "csrf": token})
    assert "уже есть" in unquote(r.headers["location"])
    assert epub.read_bytes() == before


def test_https_cookie_secure_behind_proxy(app_client):
    c = app_client
    r = c.post("/login", data={"username": "admin", "password": "admin123",
                               "csrf": c.csrf("/login"), "next": "/"},
               headers={"X-Forwarded-Proto": "https"})
    assert r.status_code == 303
    cookie = r.headers.get("set-cookie", "")
    assert "biblio_session=" in cookie and "Secure" in cookie and "HttpOnly" in cookie