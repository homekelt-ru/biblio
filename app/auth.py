"""Пользователи, сессии и настройки Biblio.

Хранятся в собственном SQLite-файле CONFIG_DIR/app.db (не в библиотеке Calibre).
Пароли — PBKDF2-SHA256 с солью (stdlib, без внешних зависимостей).
Сессии — случайный токен в HttpOnly-cookie, серверная таблица sessions.
"""
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager

SESSION_COOKIE = "biblio_session"
CSRF_COOKIE = "biblio_csrf"
SESSION_TTL = 30 * 24 * 3600  # 30 дней
ROLES = ("admin", "user")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user',
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    csrf TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS shelves (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS shelf_books (
    shelf_id INTEGER NOT NULL REFERENCES shelves(id) ON DELETE CASCADE,
    book_id INTEGER NOT NULL,
    added_at INTEGER NOT NULL,
    PRIMARY KEY (shelf_id, book_id)
);
"""


def db_path():
    return os.path.join(os.environ.get("CONFIG_DIR", "/config"), "app.db")


@contextmanager
def app_db():
    path = db_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


# ---------- пароли ----------

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
    return f"pbkdf2_sha256$200000${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iters, salt_hex, hash_hex = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                 bytes.fromhex(salt_hex), int(iters))
        return hmac.compare_digest(dk.hex(), hash_hex)
    except Exception:
        return False


# ---------- инициализация ----------

def init_db():
    with app_db() as con:
        con.executescript(SCHEMA)
        if con.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            con.execute(
                "INSERT INTO users (username, password_hash, role, created_at) VALUES (?,?,?,?)",
                ("admin", hash_password("admin123"), "admin", int(time.time())))
            print("Biblio: создан пользователь admin / admin123 — обязательно смените пароль!",
                  flush=True)
        con.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('registration_enabled', '0')")
        con.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('public_access', '0')")


# ---------- пользователи ----------

def list_users():
    with app_db() as con:
        return [dict(r) for r in con.execute(
            "SELECT id, username, role, created_at FROM users ORDER BY id")]


def get_user(user_id):
    with app_db() as con:
        row = con.execute(
            "SELECT id, username, role, created_at FROM users WHERE id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


def get_user_by_username(username):
    with app_db() as con:
        row = con.execute(
            "SELECT id, username, password_hash, role FROM users WHERE username = ?",
            (username,)).fetchone()
    return dict(row) if row else None


def create_user(username: str, password: str, role: str = "user") -> int:
    role = role if role in ROLES else "user"
    with app_db() as con:
        cur = con.execute(
            "INSERT INTO users (username, password_hash, role, created_at) VALUES (?,?,?,?)",
            (username, hash_password(password), role, int(time.time())))
        return cur.lastrowid


def delete_user(user_id: int):
    with app_db() as con:
        con.execute("DELETE FROM users WHERE id = ?", (user_id,))


def set_role(user_id: int, role: str):
    if role not in ROLES:
        raise ValueError("bad role")
    with app_db() as con:
        con.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))


def set_password(user_id: int, password: str):
    with app_db() as con:
        con.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                    (hash_password(password), user_id))


def count_admins() -> int:
    with app_db() as con:
        return con.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()[0]


def user_count() -> int:
    with app_db() as con:
        return con.execute("SELECT COUNT(*) FROM users").fetchone()[0]


# ---------- сессии ----------

def create_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    now = int(time.time())
    with app_db() as con:
        con.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
        con.execute(
            "INSERT INTO sessions (token, user_id, csrf, created_at, expires_at) VALUES (?,?,?,?,?)",
            (token, user_id, csrf, now, now + SESSION_TTL))
    return token


def session_user(token: str):
    if not token:
        return None
    with app_db() as con:
        row = con.execute(
            "SELECT s.token, s.csrf, s.expires_at, s.user_id, u.id, u.username, u.role "
            "FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token = ?",
            (token,)).fetchone()
    if not row:
        return None
    if row["expires_at"] < int(time.time()):
        delete_session(token)
        return None
    return dict(row)


def delete_session(token: str):
    if not token:
        return
    with app_db() as con:
        con.execute("DELETE FROM sessions WHERE token = ?", (token,))


def delete_user_sessions(user_id: int, keep_token: str = None):
    """Удалить сессии пользователя (кроме keep_token, если задан)."""
    with app_db() as con:
        if keep_token:
            con.execute("DELETE FROM sessions WHERE user_id = ? AND token != ?",
                        (user_id, keep_token))
        else:
            con.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


# ---------- настройки ----------

def get_setting(key: str, default=None):
    with app_db() as con:
        row = con.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str):
    with app_db() as con:
        con.execute(
            "INSERT INTO settings (key, value) VALUES (?,?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)))


def registration_enabled() -> bool:
    return get_setting("registration_enabled", "0") == "1"


def public_access() -> bool:
    """Открытый доступ: чтение и скачивание без входа (локальная библиотека)."""
    return get_setting("public_access", "0") == "1"


# ---------- полки (личные коллекции книг) ----------

def list_shelves(user_id: int):
    with app_db() as con:
        return [dict(r) for r in con.execute(
            "SELECT s.id, s.name, "
            "(SELECT COUNT(*) FROM shelf_books sb WHERE sb.shelf_id = s.id) AS cnt "
            "FROM shelves s WHERE s.user_id = ? ORDER BY s.name COLLATE NOCASE",
            (user_id,))]


def get_shelf(shelf_id: int):
    with app_db() as con:
        row = con.execute("SELECT id, user_id, name FROM shelves WHERE id = ?",
                          (shelf_id,)).fetchone()
    return dict(row) if row else None


def create_shelf(user_id: int, name: str) -> int:
    with app_db() as con:
        cur = con.execute("INSERT INTO shelves (user_id, name, created_at) VALUES (?,?,?)",
                          (user_id, name, int(time.time())))
        return cur.lastrowid


def delete_shelf(shelf_id: int):
    with app_db() as con:
        con.execute("DELETE FROM shelves WHERE id = ?", (shelf_id,))


def shelf_book_ids(shelf_id: int):
    with app_db() as con:
        return [r["book_id"] for r in con.execute(
            "SELECT book_id FROM shelf_books WHERE shelf_id = ? ORDER BY added_at DESC",
            (shelf_id,))]


def toggle_shelf_book(shelf_id: int, book_id: int) -> bool:
    """Добавить/убрать книгу с полки. Возвращает True, если теперь книга на полке."""
    with app_db() as con:
        row = con.execute("SELECT 1 FROM shelf_books WHERE shelf_id = ? AND book_id = ?",
                          (shelf_id, book_id)).fetchone()
        if row:
            con.execute("DELETE FROM shelf_books WHERE shelf_id = ? AND book_id = ?",
                        (shelf_id, book_id))
            return False
        con.execute("INSERT INTO shelf_books (shelf_id, book_id, added_at) VALUES (?,?,?)",
                    (shelf_id, book_id, int(time.time())))
        return True


def user_shelf_book_ids(user_id: int, book_id: int) -> set:
    """Множество id полок пользователя, на которых лежит книга."""
    with app_db() as con:
        return {r["shelf_id"] for r in con.execute(
            "SELECT sb.shelf_id FROM shelf_books sb JOIN shelves s ON s.id = sb.shelf_id "
            "WHERE s.user_id = ? AND sb.book_id = ?", (user_id, book_id))}