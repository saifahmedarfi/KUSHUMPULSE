"""Daily SQLite backups using the online backup API (safe while running)."""
import sqlite3
import time
from datetime import datetime

from . import paths, log

L = log.get("backup")


def make_backup(store, keep=14, reason="daily"):
    d = paths.backups_dir()
    d.mkdir(parents=True, exist_ok=True)
    name = f"kushum-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{reason}.db"
    target = d / name
    dst = sqlite3.connect(str(target))
    try:
        store.conn.backup(dst)
    finally:
        dst.close()
    try:
        target.chmod(0o600)
    except OSError:
        pass
    prune(keep)
    L.info("backup written: %s", target.name)
    return target


def prune(keep):
    files = sorted(paths.backups_dir().glob("kushum-*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    for f in files[keep:]:
        try:
            f.unlink()
        except OSError:
            pass


def maybe_daily(store, cfg):
    if not cfg["backup"]["enabled"]:
        return None
    last = int(store.meta_get("last_backup", "0") or 0)
    if time.time() - last < 20 * 3600:
        return None
    try:
        p = make_backup(store, cfg["backup"]["keep"])
        store.meta_set("last_backup", int(time.time()))
        return p
    except (sqlite3.Error, OSError) as e:
        L.error("backup failed: %s", e)
        return None


def list_backups():
    return sorted(paths.backups_dir().glob("kushum-*.db"), key=lambda p: p.stat().st_mtime, reverse=True)


def restore(store, backup_path):
    """Replace the live database with a backup (a safety backup is made first)."""
    make_backup(store, keep=60, reason="pre-restore")
    src = sqlite3.connect(str(backup_path))
    try:
        if src.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise sqlite3.DatabaseError("backup failed integrity check")
        src.backup(store.conn)
    finally:
        src.close()
