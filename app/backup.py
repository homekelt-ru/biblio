"""Резервные копии Biblio (используется в /admin/backup).

Создаёт согласованные снимки SQLite (app.db и metadata.db) через backup API
и упаковывает в tar.gz. Файлы книг в архив не входят.
"""
import os
import shutil
import sqlite3
import tarfile
import tempfile
from datetime import datetime

from . import auth, calibre_db


def _snapshot(src: str, dst: str):
    con = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=30)
    try:
        out = sqlite3.connect(dst)
        con.backup(out)
        out.close()
    finally:
        con.close()


def make_backup_archive():
    """Возвращает (путь к временному tar.gz в своей папке, имя файла)."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    name = f"biblio-backup-{stamp}.tar.gz"
    tmp = tempfile.mkdtemp(prefix="biblio-backup-")
    out = os.path.join(tmp, name)
    try:
        with tarfile.open(out, "w:gz") as tar:
            app_db = auth.db_path()
            if os.path.isfile(app_db):
                snap = os.path.join(tmp, "app.db")
                _snapshot(app_db, snap)
                tar.add(snap, arcname="app.db")
            meta = os.path.join(calibre_db.LIBRARY_PATH, "metadata.db")
            if os.path.isfile(meta):
                snap = os.path.join(tmp, "metadata.db")
                _snapshot(meta, snap)
                tar.add(snap, arcname="metadata.db")
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return out, name
