"""Read ChatGPT / Claude / Gemini conversation links from Firefox's history.

Privacy: only URLs on chatgpt.com, chat.openai.com, claude.ai and gemini.google.com are
queried. Nothing else from your history is read. Firefox keeps its database open, so we
copy places.sqlite (+ its WAL) into a private temp dir under $XDG_RUNTIME_DIR (RAM, mode
700), read it, and delete the copy immediately. Cookies, passwords and sessions are never
touched. Nothing leaves this computer.
"""
import configparser
import os
import shutil
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

from . import log
from .chats import identify

L = log.get("firefox")

ROOTS = [
    "~/snap/firefox/common/.mozilla/firefox",        # Ubuntu snap
    "~/.mozilla/firefox",                            # deb / tarball
    "~/.var/app/org.mozilla.firefox/.mozilla/firefox",  # flatpak
]

QUERY = """
SELECT p.url, p.title, p.last_visit_date,
       (SELECT MIN(v.visit_date) FROM moz_historyvisits v WHERE v.place_id = p.id) AS first_visit,
       (SELECT COUNT(DISTINCT v.visit_date / 86400000000) FROM moz_historyvisits v WHERE v.place_id = p.id) AS days
FROM moz_places p
WHERE (p.url LIKE 'https://chatgpt.com/%' OR p.url LIKE 'https://chat.openai.com/%'
       OR p.url LIKE 'https://claude.ai/chat/%' OR p.url LIKE 'https://gemini.google.com/%')
  AND p.last_visit_date > ?
"""


def profiles(root_override=None):
    """All Firefox profile dirs that have a history database, most recently used first."""
    roots = [Path(root_override)] if root_override else [Path(os.path.expanduser(r)) for r in ROOTS]
    found = {}
    for root in roots:
        if not root.is_dir():
            continue
        for d in root.iterdir():
            db = d / "places.sqlite"
            if d.is_dir() and db.is_file():
                found[str(d.resolve())] = d
        # profiles.ini may point outside the root (IsRelative=0)
        ini = root / "profiles.ini"
        if ini.is_file():
            cp = configparser.ConfigParser(interpolation=None)
            try:
                cp.read(ini)
            except configparser.Error:
                continue
            for sec in cp.sections():
                if cp.has_option(sec, "Path"):
                    p = cp.get(sec, "Path")
                    d = (root / p) if cp.get(sec, "IsRelative", fallback="1") == "1" else Path(p)
                    if (d / "places.sqlite").is_file():
                        found[str(d.resolve())] = d
    return sorted(found.values(), key=lambda d: _mtime(d), reverse=True)


def _mtime(profile):
    m = 0.0
    for n in ("places.sqlite", "places.sqlite-wal"):
        try:
            m = max(m, (profile / n).stat().st_mtime)
        except OSError:
            pass
    return m


def changed_since(profile, ts):
    return _mtime(profile) > ts


def read_conversations(profile, since_us=0):
    """-> list of dicts {platform, key, url, title, last_visit, first_visit, visit_days} (times in seconds)."""
    base = os.environ.get("XDG_RUNTIME_DIR") or None
    tmp = tempfile.mkdtemp(prefix="kushum-ff-", dir=base)
    os.chmod(tmp, 0o700)
    try:
        for n in ("places.sqlite", "places.sqlite-wal"):
            src = profile / n
            if src.exists():
                shutil.copyfile(src, os.path.join(tmp, n))
        con = sqlite3.connect(f"file:{os.path.join(tmp, 'places.sqlite')}?mode=ro", uri=True, timeout=2)
        try:
            rows = con.execute(QUERY, (int(since_us),)).fetchall()
        finally:
            con.close()
    except (OSError, sqlite3.Error) as e:
        L.warning("could not read Firefox history in %s: %s", profile.name, e)
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    out = {}
    for url, title, last_us, first_us, days in rows:
        ident = identify(url)
        if not ident or not last_us:
            continue
        platform, key, curl = ident
        item = out.get(key)
        rec = {"platform": platform, "key": key, "url": curl, "title": title or "",
               "last_visit": int(last_us // 1_000_000), "first_visit": int((first_us or last_us) // 1_000_000),
               "visit_days": int(days or 1), "last_us": int(last_us)}
        if item is None:
            out[key] = rec
        else:   # same chat under two URLs (e.g. /g/…/c/id and /c/id)
            item["last_visit"] = max(item["last_visit"], rec["last_visit"])
            item["first_visit"] = min(item["first_visit"], rec["first_visit"])
            item["visit_days"] = max(item["visit_days"], rec["visit_days"])
            item["last_us"] = max(item["last_us"], rec["last_us"])
            if not item["title"]:
                item["title"] = rec["title"]
    return list(out.values())


def fmt(ts):
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
