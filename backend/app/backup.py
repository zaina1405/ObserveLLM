"""Back up and restore the world. Run inside the container:

    python -m app.backup                      # write a backup, upload it if BACKUP_PUT_URL is set
    python -m app.backup --restore FILE.gz    # put a backup in place (stop the app first)

Uses SQLite's online backup, so the world keeps running while it is copied."""

from __future__ import annotations

import argparse
import gzip
import os
import shutil
import sqlite3
import sys
import tempfile
import urllib.request
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from app.config import get_settings

KEEP_LOCAL = 7


def make_backup(database: Path, folder: Path) -> Path:
    if not database.exists():
        raise SystemExit(f"no database at {database}")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"fishbowl-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.db.gz"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        copy = Path(tmp) / "copy.db"
        with closing(sqlite3.connect(database)) as src, closing(sqlite3.connect(copy)) as dst:
            src.backup(dst)
        check(copy)
        packed = Path(tmp) / "copy.db.gz"
        with copy.open("rb") as f, gzip.open(packed, "wb") as g:
            shutil.copyfileobj(f, g)
        packed.replace(target)  # only a complete file ever gets the final name
    for old in sorted(folder.glob("fishbowl-*.db.gz"))[:-KEEP_LOCAL]:
        old.unlink()
    return target


def check(database: Path) -> None:
    with closing(sqlite3.connect(database)) as conn:
        result = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise SystemExit(f"backup is damaged: {result}")
        if not conn.execute("SELECT 1 FROM snapshot").fetchone():
            raise SystemExit("backup holds no world")


def upload(file: Path, base_url: str) -> None:
    """PUT to an Oracle Object Storage pre-authenticated request URL (or any
    URL that accepts a PUT under it)."""
    if not base_url.startswith("https://"):
        raise SystemExit("BACKUP_PUT_URL must start with https://")
    with file.open("rb") as f:
        req = urllib.request.Request(base_url.rstrip("/") + "/" + file.name, data=f, method="PUT",
                                     headers={"Content-Length": str(file.stat().st_size), "Content-Type": "application/gzip"})
        with urllib.request.urlopen(req, timeout=300) as resp:
            if resp.status >= 300:
                raise SystemExit(f"upload failed: HTTP {resp.status}")


def restore(file: Path, database: Path) -> None:
    database.parent.mkdir(parents=True, exist_ok=True)
    fresh = database.with_suffix(".restoring")
    with gzip.open(file, "rb") as g, fresh.open("wb") as f:
        shutil.copyfileobj(g, f)
    check(fresh)
    if database.exists():  # never throw the current world away
        with closing(sqlite3.connect(database)) as conn:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        database.replace(database.with_suffix(f".before-restore-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"))
    for extra in ("-wal", "-shm"):
        Path(str(database) + extra).unlink(missing_ok=True)
    fresh.replace(database)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--restore", type=Path, metavar="FILE.gz")
    args = parser.parse_args()
    database = get_settings().database_path
    if args.restore:
        restore(args.restore, database)
        print(f"restored {args.restore.name}")
        return
    file = make_backup(database, database.parent / "backups")
    print(f"wrote {file}")
    url = os.environ.get("BACKUP_PUT_URL", "").strip()
    if url:
        try:
            upload(file, url)
        except OSError as e:  # the URL is a secret, so it is not printed
            sys.exit(f"upload failed: {getattr(e, 'code', None) or type(e).__name__}")
        print("uploaded")
    else:
        print("BACKUP_PUT_URL is not set, so this backup only exists on this server")


if __name__ == "__main__":
    main()
