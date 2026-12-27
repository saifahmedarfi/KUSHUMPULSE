"""User settings stored as JSON with validation and safe fallback.

A corrupted file is moved aside (settings.json.corrupt-<ts>) and defaults are
used, so the companion always starts.
"""
import copy
import json
import os
import re
import shutil
import tempfile
import time

from . import paths, log

L = log.get("config")

PERSONALITIES = ("gentle", "strict", "chaotic")

DEFAULTS = {
    "personality": "gentle",
    "companion_name": "Kushum",
    "user_name": "",
    "reminders": {
        "enabled": True,
        "inactivity_enabled": True,
        "inactivity_gentle_hours": 24,
        "inactivity_strong_hours": 72,
        "absence_days": 5,
        "watch_statuses": ["in_progress", "planned", "paused"],
        "deadline_enabled": True,
        "deadline_warn_hours": [72, 24, 3],
        "daily_enabled": True,
        "daily_time": "10:00",
        "daily_days": [0, 1, 2, 3, 4, 5, 6],      # Monday=0
        "auto_detect_activity": True,
        "min_priority": 1,                          # 1 low .. 4 critical
        "chat_followup_enabled": True,              # suggest turning promising AI chats into projects
        "chat_followup_hours": 20,
    },
    "limits": {
        "min_gap_minutes": 20,
        "max_per_hour": 3,
        "max_per_day": 12,
        "default_snooze_minutes": 60,
        "bubble_timeout_seconds": 90,
    },
    "quiet_hours": {"enabled": True, "start": "23:00", "end": "08:00"},
    "night": {"enabled": True, "start": "00:30", "end": "06:30"},
    "notifications": {
        # 'auto': desktop notification, plus the cat's fire and "!" when the
        # shell extension is running. 'both' / 'bubble' (cat only) / 'system'.
        "mode": "auto",
        "sound": False,
        "urgent_system_notification": True,   # deadlines also go to the tray
    },
    "appearance": {
        "theme": "auto",            # auto | dark | light
        "accent": "#b58cff",
        "opacity": 0.72,
        "blur": True,
        "scale": 1.0,
        "show_text": True,
        "animations": "full",       # full | reduced | off
        "show_over_fullscreen": False,
        "show_indicator": True,
    },
    "work": {
        "open_command": "auto",     # auto | xdg-open | code | custom command with {dir}
        "open_conversation_on_start": False,
    },
    "capture": {"port": 47321, "auto_sync": True},
    "firefox": {
        # Read ChatGPT/Claude/Gemini conversation links from Firefox history (local, read-only)
        "history_watch": True,
        "min_scan_minutes": 3,
        "inbox_days": 14,          # chats older than this at first scan are filed as "older"
    },
    "backup": {"enabled": True, "keep": 14},
    "llm": {
        # Optional local model (Ollama-compatible) for message flavour. Off by
        # default; only loopback endpoints are accepted.
        "enabled": False,
        "endpoint": "http://127.0.0.1:11434",
        "model": "llama3.2:1b",
    },
}

_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _num(v, lo, hi, default, cast=float):
    try:
        v = cast(v)
    except (TypeError, ValueError):
        return default
    if v != v:  # NaN
        return default
    return max(lo, min(hi, v))


def _time(v, default):
    return v if isinstance(v, str) and _TIME_RE.match(v) else default


def _bool(v, default):
    return v if isinstance(v, bool) else default


def _merge(defaults, data):
    out = copy.deepcopy(defaults)
    if not isinstance(data, dict):
        return out
    for k, dv in defaults.items():
        if k not in data:
            continue
        v = data[k]
        if isinstance(dv, dict):
            out[k] = _merge(dv, v)
        else:
            out[k] = v
    return out


def validate(cfg):
    """Coerce every value into a sane range. Never raises."""
    d = DEFAULTS
    c = _merge(d, cfg)
    if c["personality"] not in PERSONALITIES:
        c["personality"] = d["personality"]
    for k in ("companion_name", "user_name"):
        c[k] = str(c[k])[:40] if isinstance(c[k], str) else d[k]
    if not c["companion_name"].strip():
        c["companion_name"] = d["companion_name"]

    r, rd = c["reminders"], d["reminders"]
    for k in ("enabled", "inactivity_enabled", "deadline_enabled", "daily_enabled", "auto_detect_activity",
              "chat_followup_enabled"):
        r[k] = _bool(r[k], rd[k])
    r["inactivity_gentle_hours"] = _num(r["inactivity_gentle_hours"], 1, 24 * 60, rd["inactivity_gentle_hours"])
    r["inactivity_strong_hours"] = _num(r["inactivity_strong_hours"], 1, 24 * 90, rd["inactivity_strong_hours"])
    if r["inactivity_strong_hours"] <= r["inactivity_gentle_hours"]:
        r["inactivity_strong_hours"] = r["inactivity_gentle_hours"] * 3
    r["absence_days"] = _num(r["absence_days"], 1, 365, rd["absence_days"])
    statuses = [s for s in (r["watch_statuses"] if isinstance(r["watch_statuses"], list) else [])
                if s in ("idea", "planned", "in_progress", "paused")]
    r["watch_statuses"] = statuses or list(rd["watch_statuses"])
    warn = r["deadline_warn_hours"] if isinstance(r["deadline_warn_hours"], list) else rd["deadline_warn_hours"]
    warn = sorted({_num(h, 0.25, 24 * 60, None) for h in warn if _num(h, 0.25, 24 * 60, None)}, reverse=True)
    r["deadline_warn_hours"] = warn[:6] or list(rd["deadline_warn_hours"])
    r["daily_time"] = _time(r["daily_time"], rd["daily_time"])
    days = r["daily_days"] if isinstance(r["daily_days"], list) else rd["daily_days"]
    r["daily_days"] = sorted({int(x) for x in days if isinstance(x, int) and 0 <= x <= 6})
    r["min_priority"] = int(_num(r["min_priority"], 1, 4, rd["min_priority"], int))
    r["chat_followup_hours"] = _num(r["chat_followup_hours"], 1, 24 * 30, rd["chat_followup_hours"])

    lm, ld = c["limits"], d["limits"]
    lm["min_gap_minutes"] = _num(lm["min_gap_minutes"], 0, 24 * 60, ld["min_gap_minutes"])
    lm["max_per_hour"] = int(_num(lm["max_per_hour"], 1, 60, ld["max_per_hour"], int))
    lm["max_per_day"] = int(_num(lm["max_per_day"], 1, 500, ld["max_per_day"], int))
    lm["default_snooze_minutes"] = int(_num(lm["default_snooze_minutes"], 1, 24 * 60 * 7, ld["default_snooze_minutes"], int))
    lm["bubble_timeout_seconds"] = int(_num(lm["bubble_timeout_seconds"], 5, 3600, ld["bubble_timeout_seconds"], int))

    for sect in ("quiet_hours", "night"):
        q, qd = c[sect], d[sect]
        q["enabled"] = _bool(q["enabled"], qd["enabled"])
        q["start"] = _time(q["start"], qd["start"])
        q["end"] = _time(q["end"], qd["end"])

    n, nd = c["notifications"], d["notifications"]
    if n["mode"] not in ("auto", "both", "bubble", "system"):
        n["mode"] = nd["mode"]
    n["sound"] = _bool(n["sound"], nd["sound"])
    n["urgent_system_notification"] = _bool(n["urgent_system_notification"], nd["urgent_system_notification"])

    a, ad = c["appearance"], d["appearance"]
    if a["theme"] not in ("auto", "dark", "light"):
        a["theme"] = ad["theme"]
    if not (isinstance(a["accent"], str) and _COLOR_RE.match(a["accent"])):
        a["accent"] = ad["accent"]
    a["opacity"] = round(_num(a["opacity"], 0.2, 1.0, ad["opacity"]), 2)
    a["scale"] = round(_num(a["scale"], 0.7, 1.6, ad["scale"]), 2)
    for k in ("blur", "show_text", "show_over_fullscreen", "show_indicator"):
        a[k] = _bool(a[k], ad[k])
    if a["animations"] not in ("full", "reduced", "off"):
        a["animations"] = ad["animations"]

    w, wd = c["work"], d["work"]
    if not isinstance(w["open_command"], str) or not w["open_command"].strip():
        w["open_command"] = wd["open_command"]
    w["open_command"] = w["open_command"][:300]
    w["open_conversation_on_start"] = _bool(w["open_conversation_on_start"], wd["open_conversation_on_start"])

    c["capture"]["port"] = int(_num(c["capture"]["port"], 1024, 65535, d["capture"]["port"], int))
    c["capture"]["auto_sync"] = _bool(c["capture"]["auto_sync"], True)
    f, fd = c["firefox"], d["firefox"]
    f["history_watch"] = _bool(f["history_watch"], fd["history_watch"])
    f["min_scan_minutes"] = _num(f["min_scan_minutes"], 1, 120, fd["min_scan_minutes"])
    f["inbox_days"] = int(_num(f["inbox_days"], 1, 365, fd["inbox_days"], int))
    c["backup"]["enabled"] = _bool(c["backup"]["enabled"], True)
    c["backup"]["keep"] = int(_num(c["backup"]["keep"], 1, 365, 14, int))

    lg, lgd = c["llm"], d["llm"]
    lg["enabled"] = _bool(lg["enabled"], False)
    ep = lg["endpoint"] if isinstance(lg["endpoint"], str) else lgd["endpoint"]
    if not re.match(r"^http://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?/?$", ep):
        ep = lgd["endpoint"]
    lg["endpoint"] = ep.rstrip("/")
    lg["model"] = str(lg["model"])[:80] if isinstance(lg["model"], str) else lgd["model"]
    return c


def load():
    p = paths.config_path()
    if not p.exists():
        return validate({})
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        return validate(data)
    except (OSError, ValueError) as e:
        bad = p.with_name(f"settings.json.corrupt-{int(time.time())}")
        try:
            shutil.move(str(p), str(bad))
            L.warning("settings.json was unreadable (%s); moved to %s and using defaults", e, bad.name)
        except OSError:
            L.warning("settings.json unreadable (%s); using defaults", e)
        cfg = validate({})
        save(cfg)
        return cfg


def save(cfg):
    cfg = validate(cfg)
    p = paths.config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".settings-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, sort_keys=True)
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return cfg


def update(patch):
    """Deep-merge a partial dict into the stored settings."""
    cfg = load()

    def deep(dst, src):
        for k, v in src.items():
            if isinstance(v, dict) and isinstance(dst.get(k), dict):
                deep(dst[k], v)
            else:
                dst[k] = v
    deep(cfg, patch if isinstance(patch, dict) else {})
    return save(cfg)
