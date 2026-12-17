#!/usr/bin/env python3
"""Резервная копия Biblio: app.db (пользователи/настройки/полки) + metadata.db (каталог Calibre).

Создаёт согласованные снимки SQLite через backup API и упаковывает в tar.gz.
Файлы книг по умолчанию НЕ копируются (библиотека обычно большая) — передайте
--with-books, чтобы включить в архив и книги.

Использование:
  python3 tools/backup.py --config /config --library /books --out /backups --keep 14
  python3 tools/backup.py --config config --library /var/calibre --out /tmp/backups --with-books

Пример cron (docker):
  15 3 * * * docker run --rm \\
    -v /opt/calibre/config:/config:ro -v /var/calibre:/books:ro \\
    -v /opt/calibre/backups:/backups -v /opt/calibre/tools:/tools:ro \\
    python:3.12-slim python3 /tools/backup.py --config /config --library /books \\
    --out /backups --keep 14 >> /var/log/biblio-backup.log 2>&1
"""
import argparse
import os
import sqlite3
import sys
import tarfile
import tempfile
from datetime import datetime


def snapshot_sqlite(src: str, dst: str) -> bool:
    """Согласованный снимок SQLite (безопасен при работающем приложении)."""
    if not os.path.isfile(src):
        return False
    con = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=30)
    try:
        out = sqlite3.connect(dst)
        con.backup(out)
        out.close()
    finally:
        con.close()
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="Резервная копия Biblio (app.db + metadata.db)")
    ap.add_argument("--config", default="/config", help="папка с app.db (CONFIG_DIR)")
    ap.add_argument("--library", default="/books", help="папка библиотеки (metadata.db)")
    ap.add_argument("--out", default=None, help="куда класть архивы (по умолчанию CONFIG/backups)")
    ap.add_argument("--keep", type=int, default=14, help="сколько последних архивов хранить (0 — все)")
    ap.add_argument("--with-books", action="store_true", help="включить в архив файлы книг")
    args = ap.parse_args()

    out_dir = args.out or os.path.join(args.config, "backups")
    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    final = os.path.join(out_dir, f"biblio-backup-{stamp}.tar.gz")

    with tempfile.TemporaryDirectory() as tmp:
        snapdir = os.path.join(tmp, "snapshot")
        os.makedirs(snapdir)
        included = []
        if snapshot_sqlite(os.path.join(args.config, "app.db"), os.path.join(snapdir, "app.db")):
            included.append("app.db")
        if snapshot_sqlite(os.path.join(args.library, "metadata.db"),
                           os.path.join(snapdir, "metadata.db")):
            included.append("metadata.db")
        if not included:
            sys.exit("Не найдены ни app.db, ни metadata.db — проверьте --config и --library")

        with tarfile.open(final, "w:gz") as tar:
            for name in included:
                tar.add(os.path.join(snapdir, name), arcname=name)
            if args.with_books:
                for name in sorted(os.listdir(args.library)):
                    if name == "metadata.db":
                        continue
                    tar.add(os.path.join(args.library, name), arcname=f"library/{name}")

    backups = sorted(n for n in os.listdir(out_dir)
                     if n.startswith("biblio-backup-") and n.endswith(".tar.gz"))
    if args.keep > 0:
        for old in backups[:-args.keep]:
            os.remove(os.path.join(out_dir, old))

    print(f"Бэкап создан: {final} ({os.path.getsize(final)} байт; файлы: {', '.join(included)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())