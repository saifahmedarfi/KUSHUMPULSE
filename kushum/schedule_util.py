"""Pure time helpers (local time, DST-safe via datetime)."""
import json
from datetime import datetime, timedelta


def parse_hm(s):
    h, m = s.split(":")
    return int(h), int(m)


def local(ts):
    return datetime.fromtimestamp(ts)


def at_time(day_dt, hm):
    h, m = parse_hm(hm)
    return day_dt.replace(hour=h, minute=m, second=0, microsecond=0)


def in_window(ts, start, end):
    """True if local time of ts lies in [start, end) (may wrap midnight)."""
    d = local(ts)
    mins = d.hour * 60 + d.minute
    sh, sm = parse_hm(start)
    eh, em = parse_hm(end)
    s, e = sh * 60 + sm, eh * 60 + em
    if s == e:
        return False
    if s < e:
        return s <= mins < e
    return mins >= s or mins < e


def next_boundary(ts, times):
    """Next timestamp > ts at which local clock hits any of the HH:MM in `times`."""
    d = local(ts)
    best = None
    for hm in times:
        for add in (0, 1):
            cand = at_time(d + timedelta(days=add), hm)
            c = int(cand.timestamp())
            if c > ts and (best is None or c < best):
                best = c
                break
    return best


def window_end(ts, start, end):
    """If ts is inside the window, the timestamp when it ends, else ts."""
    if not in_window(ts, start, end):
        return ts
    return next_boundary(ts, [end])


def next_fire(r, after):
    """Next fire time strictly after `after` for a reminder row/dict, or None."""
    kind = r["kind"]
    if kind == "once":
        at = r.get("at")
        if not at:
            return None
        # a one-time reminder that has never fired stays due even if in the past
        if r.get("last_fired_at"):
            return None
        return at
    if kind == "interval":
        iv = int(r.get("interval_minutes") or 0) * 60
        if iv <= 0:
            return None
        base = r.get("last_fired_at") or r.get("created_at") or after
        n = base + iv
        if n <= after:
            n = after + iv - ((after - base) % iv)
        return n
    if kind in ("daily", "weekly"):
        hm = r.get("time_of_day")
        if not hm:
            return None
        days = None
        if kind == "weekly":
            raw = r.get("days")
            days = set(json.loads(raw) if isinstance(raw, str) else (raw or []))
            if not days:
                return None
        d = local(after)
        for add in range(0, 8):
            day = d + timedelta(days=add)
            if days is not None and day.weekday() not in days:
                continue
            cand = int(at_time(day, hm).timestamp())
            if cand > after:
                return cand
        return None
    return None


def humanize_delta(seconds):
    seconds = abs(int(seconds))
    if seconds < 90:
        return "a minute"
    m = seconds // 60
    if m < 60:
        return f"{m} minutes"
    h = m // 60
    if h < 36:
        return "an hour" if h == 1 else f"{h} hours"
    d = h // 24
    if d < 14:
        return "a day" if d == 1 else f"{d} days"
    w = d // 7
    if w < 9:
        return f"{w} weeks"
    return f"{d // 30} months"


def humanize_ago(ts, now_ts):
    if not ts:
        return "never"
    diff = now_ts - ts
    if diff < 60:
        return "just now"
    return humanize_delta(diff) + " ago"


def humanize_until(ts, now_ts):
    diff = ts - now_ts
    if diff < 0:
        return humanize_delta(diff) + " overdue"
    return "in " + humanize_delta(diff)
