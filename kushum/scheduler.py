"""Reminder engine: decides what (if anything) should fire now and when to wake next.

Pure logic over the Store + settings so it is unit-testable. Every reminder
has a dedupe key; a key fires once (re-firing only after an explicit snooze
expires), and global rate limits / quiet hours defer rather than drop. That
makes notification loops impossible by construction.
"""
import os
import time
from datetime import datetime, timedelta

from . import cadence, log
from .schedule_util import in_window, window_end, next_boundary, parse_hm, local, at_time

L = log.get("scheduler")

MAX_SLEEP = 30 * 60          # re-evaluate at least every 30 min (clock changes, suspend)
MIN_SLEEP = 5
DAILY_GRACE = 6 * 3600       # a missed daily session still fires within 6 h

KIND_RANK = {"overdue": 90, "task_overdue": 85, "deadline_soon": 80, "task_due": 75, "custom": 70,
             "daily_session": 50, "inactive_2": 40, "inactive_1": 30, "absent": 20,
             "chat_followup": 15, "chat_digest": 12, "check_in": 10}
CHAT_GAP = 6 * 3600         # at most one "turn this chat into a project?" every 6 hours
CHAT_RECENT = 14 * 86400


def dir_mtime(path):
    """Cheap 'did I work on this?' probe: top-level entries + git metadata only."""
    try:
        if not path or not os.path.isdir(path):
            return 0
        best = os.stat(path).st_mtime
        for extra in (".git/index", ".git/HEAD", ".git/logs/HEAD"):
            try:
                best = max(best, os.stat(os.path.join(path, extra)).st_mtime)
            except OSError:
                pass
        with os.scandir(path) as it:
            for i, e in enumerate(it):
                if i > 300:
                    break
                if e.name.startswith(".") and e.name != ".git":
                    continue
                try:
                    best = max(best, e.stat(follow_symlinks=False).st_mtime)
                except OSError:
                    pass
        return int(best)
    except OSError:
        return 0


class Engine:
    def __init__(self, store, get_cfg):
        self.store = store
        self._raw_cfg = get_cfg
        self.started = int(time.time())

    def get_cfg(self):
        # the personality decides how often Kushum speaks up (see cadence.py)
        return cadence.apply(self._raw_cfg())

    # -- candidates -----------------------------------------------------
    def _fresh(self, key):
        return self.store.notification_by_key(key) is None

    def candidates(self, t, wakes):
        cfg = self.get_cfg()
        rc = cfg["reminders"]
        s = self.store
        out = []
        session = s.active_session()
        in_session = session is not None

        # 1) snoozed notifications whose snooze has expired
        for n in s.conn.execute("SELECT * FROM notifications WHERE status='snoozed' AND snooze_until IS NOT NULL"):
            n = dict(n)
            if n["snooze_until"] <= t:
                out.append({"key": n["dedupe_key"], "event": n["kind"], "level": n["level"],
                            "project_id": n["project_id"], "task_id": n["task_id"],
                            "reminder_id": n["reminder_id"], "refire": True})
            else:
                wakes.append(n["snooze_until"])

        # 2) custom reminders
        for r in s.list_reminders(include_disabled=False):
            nf = r["next_fire_at"]
            if not nf:
                continue
            if r["snoozed_until"] and r["snoozed_until"] > t:
                wakes.append(r["snoozed_until"])
                continue
            if nf <= t:
                key = f"rem:{r['id']}:{nf}"
                if self._fresh(key):
                    out.append({"key": key, "event": "custom", "level": r["priority"], "reminder_id": r["id"],
                                "project_id": r["project_id"], "task_id": r["task_id"], "title": r["title"],
                                "message": r["message"], "priority": r["priority"]})
                else:
                    # already shown for this occurrence; advance the schedule
                    s.reminder_fired(r["id"], t)
            else:
                wakes.append(nf)

        projects = s.list_projects(statuses=("idea", "planned", "in_progress", "paused"), sort=None)

        # 3) deadlines (projects) and task due dates
        if rc["deadline_enabled"]:
            warn = rc["deadline_warn_hours"]
            for p in projects:
                if p["deadline"]:
                    self._deadline(out, wakes, t, warn, p["deadline"], f"deadline:{p['id']}:{p['deadline']}",
                                   f"overdue:{p['id']}:{p['deadline']}", "deadline_soon", "overdue",
                                   project_id=p["id"], priority=p["priority"])
            for task in s.conn.execute(
                    "SELECT t.* FROM tasks t JOIN projects p ON p.id=t.project_id WHERE t.done=0 AND t.due_at IS NOT NULL "
                    "AND p.status NOT IN ('completed','archived')"):
                task = dict(task)
                self._deadline(out, wakes, t, [h for h in warn if h <= 24] or [min(warn)], task["due_at"],
                               f"taskdue:{task['id']}:{task['due_at']}", f"taskover:{task['id']}:{task['due_at']}",
                               "task_due", "task_overdue", project_id=task["project_id"], task_id=task["id"],
                               priority=task["priority"])

        # 4) inactivity (suppressed while a work session is running)
        if rc["inactivity_enabled"]:
            g = rc["inactivity_gentle_hours"] * 3600
            st = rc["inactivity_strong_hours"] * 3600
            for p in projects:
                if p["status"] not in rc["watch_statuses"] or p["priority"] < rc["min_priority"]:
                    continue
                last = p["last_activity_at"]
                if rc["auto_detect_activity"] and p["directory"]:
                    m = dir_mtime(p["directory"])
                    if m > last + 60 and m <= t + 60:
                        s.touch_activity(p["id"], "detected", "files changed in project folder", at=min(m, t))
                        last = min(m, t)
                if p["snoozed_until"] and p["snoozed_until"] > t:
                    wakes.append(p["snoozed_until"])
                    continue
                if in_session and session["project_id"] == p["id"]:
                    continue
                idle = t - last
                k1, k2 = f"inact:{p['id']}:1:{last}", f"inact:{p['id']}:2:{last}"
                if idle >= st:
                    if self._fresh(k2):
                        out.append({"key": k2, "event": "inactive_2", "level": 2, "project_id": p["id"],
                                    "priority": p["priority"], "idle": idle})
                elif idle >= g:
                    if self._fresh(k1):
                        out.append({"key": k1, "event": "inactive_1", "level": 1, "project_id": p["id"],
                                    "priority": p["priority"], "idle": idle})
                    wakes.append(last + st)
                else:
                    wakes.append(last + g)

            # global absence
            last_any = s.last_any_activity()
            if last_any:
                ab = rc["absence_days"] * 86400
                if t - last_any >= ab:
                    key = f"absent:{last_any}"
                    if self._fresh(key):
                        out.append({"key": key, "event": "absent", "level": 2, "idle": t - last_any, "priority": 2})
                else:
                    wakes.append(last_any + ab)

        # 5) daily work session
        if rc["daily_enabled"] and rc["daily_days"]:
            d = local(t)
            today_at = int(at_time(d, rc["daily_time"]).timestamp())
            if d.weekday() in rc["daily_days"] and today_at <= t < today_at + DAILY_GRACE:
                key = f"daily:{d.date().isoformat()}"
                if self._fresh(key) and not in_session:
                    out.append({"key": key, "event": "daily_session", "level": 1, "priority": 2})
            for add in range(0, 8):
                day = d + timedelta(days=add)
                cand = int(at_time(day, rc["daily_time"]).timestamp())
                if cand > t and day.weekday() in rc["daily_days"]:
                    wakes.append(cand)
                    break

        # 6) promising AI chats (from Firefox) that never became projects
        if rc.get("chat_followup_enabled", True) and not in_session:
            self._chat_followup(out, wakes, t, rc["chat_followup_hours"] * 3600)

        # 6b) digest of AI chats found in Firefox since the last digest, at the personality's pace
        if rc.get("chat_followup_enabled", True) and not in_session and \
                not any(c["event"] == "chat_followup" for c in out):
            self._chat_digest(out, wakes, t)

        # 7) repeats of unanswered reminders (strict and chaotic only)
        self._repeats(out, wakes, t, {c["key"] for c in out})

        # 8) regular check-in about the top project, at the personality's pace
        if not in_session:
            self._check_in(out, wakes, t, projects)

        if in_session:
            # focus: only time-critical things interrupt a running session
            out = [c for c in out if c["event"] in ("overdue", "task_overdue", "deadline_soon", "task_due", "custom")]
        return out

    def _repeats(self, out, wakes, t, taken):
        every, most = cadence.repeat_rule(self._raw_cfg())
        if not every:
            return
        s = self.store
        for n in s.conn.execute(
                "SELECT * FROM notifications WHERE status IN ('shown','ignored') AND kind NOT IN ('reaction','check_in') "
                "AND created_at >= ? AND times_shown <= ?", (t - cadence.REPEAT_WINDOW, most)):
            n = dict(n)
            if n["dedupe_key"] in taken or not self._still_relevant(n, t):
                continue
            due = n["shown_at"] + every
            if due > t:
                wakes.append(due)
                continue
            out.append({"key": n["dedupe_key"], "event": n["kind"], "level": n["level"],
                        "project_id": n["project_id"], "task_id": n["task_id"],
                        "reminder_id": n["reminder_id"], "refire": True, "repeat": True})

    def _still_relevant(self, n, t):
        """A repeat must not resurrect a reminder the world has moved past."""
        key, s = n["dedupe_key"], self.store
        p = s.get_project(n["project_id"], with_tasks=False) if n["project_id"] else None
        if n["project_id"] and (not p or p["status"] in ("completed", "archived")):
            return False
        if key.startswith("inact:"):
            # inact:<project>:<level>:<last activity> - stale once you worked on it
            return bool(p) and str(p["last_activity_at"]) == key.rsplit(":", 1)[1]
        if key.startswith("daily:"):
            return key == f"daily:{local(t).date().isoformat()}"
        if key.startswith(("taskdue:", "taskover:")) and n["task_id"]:
            task = s.get_task(n["task_id"])
            return bool(task) and not task["done"]
        if key.startswith("chatdigest:"):
            conv = s.get_conversation(int(key.rsplit(":", 1)[1]))
            return bool(conv) and conv["status"] == "inbox"
        if key.startswith("chat:"):
            c = s.conn.execute("SELECT status FROM conversations WHERE id=?", (int(key.split(":")[1]),)).fetchone()
            return bool(c) and c[0] == "inbox"
        return True

    def _check_in(self, out, wakes, t, projects):
        active = [p for p in projects if p["status"] in ("in_progress", "planned", "paused")]
        if not active:
            return
        base = self.store.conn.execute(
            "SELECT MAX(shown_at) FROM notifications WHERE kind != 'reaction'").fetchone()[0] or self.started
        due = base + cadence.checkin_interval(self._raw_cfg(), base)
        if due > t:
            wakes.append(due)
            return
        key = f"checkin:{due}"
        if self._fresh(key):
            top = self.store.list_projects(statuses=("in_progress", "planned", "paused"), sort="smart", limit=1)
            pid = top[0]["id"] if top else active[0]["id"]
            out.append({"key": key, "event": "check_in", "level": 1, "priority": 1, "project_id": pid})

    def _chat_followup(self, out, wakes, t, after):
        from .chats import looks_like_project
        s = self.store
        last = s.conn.execute("SELECT MAX(shown_at) FROM notifications WHERE kind='chat_followup'").fetchone()[0]
        gap = cadence.chat_gap(self._raw_cfg()) or CHAT_GAP
        if last and t - last < gap:
            wakes.append(last + gap)
            return
        best, next_due = None, None
        for c in s.conn.execute("SELECT id, title, platform, first_seen, last_visit, project_score, visit_days "
                                "FROM conversations WHERE status='inbox' AND last_visit >= ?", (t - CHAT_RECENT,)):
            c = dict(c)
            if not looks_like_project(c):
                continue
            due = c["first_seen"] + after
            if due > t:
                next_due = due if next_due is None else min(next_due, due)
                continue
            if not self._fresh(f"chat:{c['id']}"):
                continue
            rank = (bool(c["title"]), c["project_score"], c["visit_days"], c["last_visit"])
            if best is None or rank > best[0]:
                best = (rank, c)
        if best:
            c = best[1]
            out.append({"key": f"chat:{c['id']}", "event": "chat_followup", "level": 1, "priority": 1,
                        "conversation_id": c["id"]})
        elif next_due:
            wakes.append(next_due)

    def _chat_digest(self, out, wakes, t):
        """New or reopened ChatGPT/Gemini/Claude chats since the last digest, in one nudge.

        The Firefox watcher keeps the conversations table current; this turns what it
        found into a regular, paced notification (gentle every 6 h at most, strict 4 h,
        chaotic 2 h), naming the most promising chat so it can become a project."""
        s = self.store
        last = s.conn.execute("SELECT MAX(shown_at) FROM notifications "
                              "WHERE kind IN ('chat_digest','chat_followup')").fetchone()[0]
        gap = cadence.chat_gap(self._raw_cfg()) or CHAT_GAP
        if last and t - last < gap:
            wakes.append(last + gap)
            return
        mark = int(s.meta_get("chat_digest_mark", "0") or 0)
        rows = [dict(r) for r in s.conn.execute(
            "SELECT id, title, platform, last_visit, visit_days, project_score FROM conversations "
            "WHERE status='inbox' AND last_visit > ? AND last_visit >= ?", (mark, t - CHAT_RECENT))]
        if not rows:
            return                      # the next Firefox scan with news calls reschedule()
        top = max(rows, key=lambda c: (bool(c["title"]), c["project_score"] or 0, c["visit_days"] or 0,
                                       c["last_visit"]))
        newest = max(c["last_visit"] for c in rows)
        key = f"chatdigest:{newest}:{top['id']}"
        if self._fresh(key):
            out.append({"key": key, "event": "chat_digest", "level": 1, "priority": 1,
                        "conversation_id": top["id"], "chat_ids": [c["id"] for c in rows], "mark": newest})

    def _deadline(self, out, wakes, t, warn, due, soon_prefix, over_key, soon_event, over_event, **extra):
        if t >= due:
            if self._fresh(over_key):
                out.append({"key": over_key, "event": over_event, "level": 3, "due": due, **extra})
            return
        applicable = [h for h in warn if t >= due - h * 3600]
        if applicable:
            h = min(applicable)
            key = f"{soon_prefix}:{h:g}"
            if self._fresh(key):
                out.append({"key": key, "event": soon_event, "level": 2, "due": due, **extra})
        for h in warn:
            w = int(due - h * 3600)
            if w > t:
                wakes.append(w)
        wakes.append(due)

    # -- gating -----------------------------------------------------------
    def gate(self, t):
        """Return (allowed, retry_at)."""
        cfg = self.get_cfg()
        s = self.store
        q = cfg["quiet_hours"]
        if q["enabled"] and in_window(t, q["start"], q["end"]):
            return False, window_end(t, q["start"], q["end"])
        lm = cfg["limits"]
        gap = int(lm["min_gap_minutes"] * 60)
        last = s.last_shown_at()
        if gap and last and t - last < gap:
            return False, last + gap
        rows = [r[0] for r in s.conn.execute(
            "SELECT shown_at FROM notifications WHERE shown_at > ? AND kind != 'reaction' ORDER BY shown_at",
            (t - 3600,))]
        if len(rows) >= lm["max_per_hour"]:
            return False, rows[len(rows) - lm["max_per_hour"]] + 3600 + 1
        midnight = int(datetime.fromtimestamp(t).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        if s.count_shown_since(midnight) >= lm["max_per_day"]:
            return False, next_boundary(t, ["00:00"])
        return True, None

    def evaluate(self, t):
        """Returns (candidate_or_None, wake_at)."""
        cfg = self.get_cfg()
        wakes = []
        if not cfg["reminders"]["enabled"]:
            return None, t + MAX_SLEEP
        cands = self.candidates(t, wakes)
        chosen = None
        if cands:
            allowed, retry = self.gate(t)
            if allowed:
                cands.sort(key=lambda c: (-(KIND_RANK.get(c["event"], 10)), -(c.get("priority") or 2),
                                          -(c.get("idle") or 0)))
                chosen = cands[0]
                # more may be waiting: come back once the min gap allows
                gap = int(cfg["limits"]["min_gap_minutes"] * 60)
                if len(cands) > 1:
                    wakes.append(t + max(gap, MIN_SLEEP))
            else:
                wakes.append(retry or t + 60)
        future = [w for w in wakes if w and w > t]
        wake = min(future) if future else t + MAX_SLEEP
        wake = max(t + MIN_SLEEP, min(wake, t + MAX_SLEEP))
        return chosen, wake
