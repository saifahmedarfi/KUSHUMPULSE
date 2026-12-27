"""SQLite storage for projects, tasks, ideas, reminders and history.

All timestamps are integer Unix epoch seconds. Connections are per-thread
(the capture web server runs in its own thread). WAL mode lets the dashboard
and the daemon use the database at the same time.

Projects are never deleted automatically: only an explicit user action
(`delete_project`) removes one, and the UI only offers that for archived
projects.
"""
import json
import os
import sqlite3
import threading
import time
from pathlib import Path

from . import paths
from .textutil import clean, clean_url, clean_list

SCHEMA_VERSION = 1

STATUSES = ("idea", "planned", "in_progress", "paused", "completed", "archived")
STATUS_LABELS = {
    "idea": "Idea", "planned": "Planned", "in_progress": "In Progress",
    "paused": "Paused", "completed": "Completed", "archived": "Archived",
}
PRIORITY_LABELS = {1: "Low", 2: "Medium", 3: "High", 4: "Critical"}
PLATFORMS = ("", "manual", "chatgpt", "claude", "gemini", "file", "other")
ACTIVE_STATUSES = ("idea", "planned", "in_progress", "paused")

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'General',
    priority INTEGER NOT NULL DEFAULT 2 CHECK (priority BETWEEN 1 AND 4),
    status TEXT NOT NULL DEFAULT 'idea'
        CHECK (status IN ('idea','planned','in_progress','paused','completed','archived')),
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    last_activity_at INTEGER NOT NULL,
    next_action TEXT NOT NULL DEFAULT '',
    deadline INTEGER,
    source_platform TEXT NOT NULL DEFAULT 'manual',
    conversation_url TEXT NOT NULL DEFAULT '',
    directory TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    objectives TEXT NOT NULL DEFAULT '',
    research_questions TEXT NOT NULL DEFAULT '',
    methodology TEXT NOT NULL DEFAULT '',
    tech_requirements TEXT NOT NULL DEFAULT '',
    progress TEXT NOT NULL DEFAULT '',
    open_questions TEXT NOT NULL DEFAULT '',
    pinned INTEGER NOT NULL DEFAULT 0,
    snoozed_until INTEGER,
    completed_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_projects_status ON projects(status);
CREATE INDEX IF NOT EXISTS idx_projects_activity ON projects(last_activity_at);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL DEFAULT 2,
    due_at INTEGER,
    created_at INTEGER NOT NULL,
    completed_at INTEGER,
    sort_order INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id, done, sort_order);

CREATE TABLE IF NOT EXISTS ideas (
    id INTEGER PRIMARY KEY,
    text TEXT NOT NULL,
    project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
    source TEXT NOT NULL DEFAULT 'manual',
    created_at INTEGER NOT NULL,
    archived INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL CHECK (kind IN ('once','daily','weekly','interval')),
    project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
    task_id INTEGER REFERENCES tasks(id) ON DELETE CASCADE,
    at INTEGER,                 -- once: absolute time
    time_of_day TEXT,           -- daily/weekly: HH:MM
    days TEXT,                  -- weekly: JSON list of weekday ints (Mon=0)
    interval_minutes INTEGER,   -- interval
    next_fire_at INTEGER,
    last_fired_at INTEGER,
    snoozed_until INTEGER,
    enabled INTEGER NOT NULL DEFAULT 1,
    priority INTEGER NOT NULL DEFAULT 2,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY,
    dedupe_key TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    level INTEGER NOT NULL DEFAULT 1,
    project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
    reminder_id INTEGER REFERENCES reminders(id) ON DELETE SET NULL,
    task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
    message TEXT NOT NULL,
    personality TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'shown'
        CHECK (status IN ('shown','acted','snoozed','dismissed','ignored','expired')),
    created_at INTEGER NOT NULL,
    shown_at INTEGER NOT NULL,
    responded_at INTEGER,
    snooze_until INTEGER,
    times_shown INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_notifications_shown ON notifications(shown_at);

CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY,
    project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
    at INTEGER NOT NULL,
    kind TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_activity_project ON activity(project_id, at);

CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    started_at INTEGER NOT NULL,
    ended_at INTEGER
);

CREATE TABLE IF NOT EXISTS captures (
    id INTEGER PRIMARY KEY,
    project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
    platform TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    raw_text TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY,
    platform TEXT NOT NULL,
    conv_key TEXT NOT NULL UNIQUE,
    url TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    first_seen INTEGER NOT NULL,
    last_visit INTEGER NOT NULL DEFAULT 0,
    visit_days INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'inbox' CHECK (status IN ('inbox','linked','ignored','old')),
    project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
    messages TEXT,
    message_count INTEGER NOT NULL DEFAULT 0,
    content_hash TEXT NOT NULL DEFAULT '',
    synced_at INTEGER,
    project_score INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'history'
);
CREATE INDEX IF NOT EXISTS idx_conversations_status ON conversations(status, last_visit);
"""

PROJECT_TEXT_FIELDS = {
    "name": 200, "description": 5000, "category": 60, "next_action": 500,
    "notes": 50_000, "objectives": 10_000, "research_questions": 10_000,
    "methodology": 10_000, "tech_requirements": 10_000, "progress": 10_000,
    "open_questions": 10_000, "directory": 1000,
}


def now():
    return int(time.time())


class Store:
    def __init__(self, path=None):
        self.path = Path(path) if path else paths.db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._init_lock = threading.Lock()
        with self._init_lock:
            self._migrate()

    # -- connection -----------------------------------------------------
    @property
    def conn(self):
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(str(self.path), timeout=10, isolation_level=None)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA busy_timeout=10000")
            self._local.conn = c
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        return c

    def close(self):
        c = getattr(self._local, "conn", None)
        if c is not None:
            c.close()
            self._local.conn = None

    def _migrate(self):
        c = self.conn
        c.executescript(SCHEMA)
        row = c.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        if row is None:
            c.execute("INSERT INTO meta(key,value) VALUES('schema_version',?)", (str(SCHEMA_VERSION),))

    def integrity_ok(self):
        r = self.conn.execute("PRAGMA integrity_check").fetchone()
        return r and r[0] == "ok"

    def tx(self):
        return _Tx(self.conn)

    def meta_get(self, key, default=None):
        r = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r[0] if r else default

    def meta_set(self, key, value):
        self.conn.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                          (key, str(value)))

    # -- projects -------------------------------------------------------
    def _project_values(self, fields):
        vals = {}
        for k, mx in PROJECT_TEXT_FIELDS.items():
            if k in fields:
                v = fields[k]
                if isinstance(v, list):
                    v = "\n".join(f"- {x}" for x in clean_list(v, 50, 1000))
                vals[k] = clean(v, mx, single_line=k in ("name", "category", "directory"))
        if "directory" in vals and vals["directory"]:
            vals["directory"] = os.path.expanduser(vals["directory"])
        if "conversation_url" in fields:
            vals["conversation_url"] = clean_url(fields["conversation_url"])
        if "priority" in fields:
            try:
                vals["priority"] = max(1, min(4, int(fields["priority"])))
            except (TypeError, ValueError):
                vals["priority"] = 2
        if "status" in fields:
            vals["status"] = fields["status"] if fields["status"] in STATUSES else "idea"
        if "source_platform" in fields:
            sp = str(fields["source_platform"] or "manual").lower()
            vals["source_platform"] = sp if sp in PLATFORMS else "other"
        for k in ("deadline", "snoozed_until"):
            if k in fields:
                v = fields[k]
                vals[k] = int(v) if v not in (None, "", 0) else None
        if "pinned" in fields:
            vals["pinned"] = 1 if fields["pinned"] else 0
        return vals

    def create_project(self, name, **fields):
        fields["name"] = name
        vals = self._project_values(fields)
        if not vals.get("name"):
            raise ValueError("Project name is required")
        t = now()
        vals.setdefault("status", "idea")
        vals.update(created_at=t, updated_at=t, last_activity_at=t)
        cols = ",".join(vals)
        q = ",".join("?" for _ in vals)
        with self.tx():
            cur = self.conn.execute(f"INSERT INTO projects({cols}) VALUES({q})", list(vals.values()))
            pid = cur.lastrowid
            self.log_activity(pid, "created", vals.get("source_platform", "manual"))
        return pid

    def update_project(self, pid, touch=True, **fields):
        vals = self._project_values(fields)
        if "name" in vals and not vals["name"]:
            raise ValueError("Project name is required")
        if not vals:
            return
        old = self.get_project(pid, with_tasks=False)
        if old is None:
            raise KeyError(pid)
        vals["updated_at"] = now()
        if "status" in vals and vals["status"] != old["status"]:
            if vals["status"] == "completed":
                vals["completed_at"] = now()
            elif old["status"] == "completed":
                vals["completed_at"] = None
        sets = ",".join(f"{k}=?" for k in vals)
        with self.tx():
            self.conn.execute(f"UPDATE projects SET {sets} WHERE id=?", [*vals.values(), pid])
            if "status" in vals and vals["status"] != old["status"]:
                self.log_activity(pid, "status", f"{old['status']}→{vals['status']}")
            elif touch:
                changed = [k for k in fields if k not in ("updated_at",)]
                self.log_activity(pid, "edited", ", ".join(sorted(changed))[:200])

    def touch_activity(self, pid, kind="activity", detail="", at=None):
        at = at or now()
        with self.tx():
            self.conn.execute("UPDATE projects SET last_activity_at=MAX(last_activity_at, ?), snoozed_until=NULL WHERE id=?",
                              (at, pid))
            self.log_activity(pid, kind, detail, at)

    def get_project(self, pid, with_tasks=True):
        r = self.conn.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        if not r:
            return None
        p = dict(r)
        if with_tasks:
            p["tasks"] = self.list_tasks(pid, pending_only=False)
        return p

    def find_project_by_name(self, name):
        r = self.conn.execute("SELECT id FROM projects WHERE lower(name)=lower(?)", (name.strip(),)).fetchone()
        return r[0] if r else None

    def list_projects(self, q=None, statuses=None, category=None, priority=None, sort="smart",
                      include_archived=False, limit=None):
        where, args = [], []
        if statuses:
            where.append(f"status IN ({','.join('?' for _ in statuses)})")
            args += list(statuses)
        elif not include_archived:
            where.append("status != 'archived'")
        if category:
            where.append("category = ?")
            args.append(category)
        if priority:
            where.append("priority >= ?")
            args.append(int(priority))
        if q:
            like = f"%{q.strip().lower()}%"
            where.append("(lower(name) LIKE ? OR lower(description) LIKE ? OR lower(category) LIKE ? "
                         "OR lower(notes) LIKE ? OR lower(next_action) LIKE ? OR lower(objectives) LIKE ? "
                         "OR id IN (SELECT project_id FROM tasks WHERE lower(title) LIKE ?))")
            args += [like] * 7
        sql = "SELECT p.*, (SELECT COUNT(*) FROM tasks t WHERE t.project_id=p.id AND t.done=0) AS open_tasks, " \
              "(SELECT title FROM tasks t WHERE t.project_id=p.id AND t.done=0 ORDER BY sort_order, id LIMIT 1) AS first_task " \
              "FROM projects p"
        if where:
            sql += " WHERE " + " AND ".join(where)
        order = {
            "name": "lower(name)",
            "updated": "updated_at DESC",
            "created": "created_at DESC",
            "activity": "last_activity_at DESC",
            "stale": "last_activity_at ASC",
            "priority": "priority DESC, last_activity_at DESC",
            "deadline": "deadline IS NULL, deadline ASC",
            "status": "CASE status WHEN 'in_progress' THEN 0 WHEN 'planned' THEN 1 WHEN 'paused' THEN 2 "
                      "WHEN 'idea' THEN 3 WHEN 'completed' THEN 4 ELSE 5 END, priority DESC",
        }.get(sort)
        if order:
            sql += " ORDER BY " + order
        rows = [dict(r) for r in self.conn.execute(sql, args)]
        if sort == "smart":
            t = now()
            rows.sort(key=lambda p: -smart_score(p, t))
        if limit:
            rows = rows[:limit]
        return rows

    def categories(self):
        return [r[0] for r in self.conn.execute(
            "SELECT DISTINCT category FROM projects WHERE category != '' ORDER BY lower(category)")]

    def delete_project(self, pid):
        """Explicit, user-initiated deletion only."""
        with self.tx():
            self.conn.execute("DELETE FROM projects WHERE id=?", (pid,))

    # -- tasks ----------------------------------------------------------
    def add_task(self, pid, title, due_at=None, priority=2):
        title = clean(title, 500, single_line=True)
        if not title:
            raise ValueError("Task title is required")
        t = now()
        with self.tx():
            so = self.conn.execute("SELECT COALESCE(MAX(sort_order),0)+1 FROM tasks WHERE project_id=?", (pid,)).fetchone()[0]
            cur = self.conn.execute(
                "INSERT INTO tasks(project_id,title,due_at,priority,created_at,sort_order) VALUES(?,?,?,?,?,?)",
                (pid, title, int(due_at) if due_at else None, max(1, min(4, int(priority or 2))), t, so))
            self.conn.execute("UPDATE projects SET updated_at=? WHERE id=?", (t, pid))
        return cur.lastrowid

    def update_task(self, tid, **fields):
        vals = {}
        if "title" in fields:
            vals["title"] = clean(fields["title"], 500, single_line=True)
            if not vals["title"]:
                raise ValueError("Task title is required")
        if "due_at" in fields:
            vals["due_at"] = int(fields["due_at"]) if fields["due_at"] else None
        if "priority" in fields:
            vals["priority"] = max(1, min(4, int(fields["priority"])))
        if "sort_order" in fields:
            vals["sort_order"] = int(fields["sort_order"])
        if not vals:
            return
        sets = ",".join(f"{k}=?" for k in vals)
        self.conn.execute(f"UPDATE tasks SET {sets} WHERE id=?", [*vals.values(), tid])

    def set_task_done(self, tid, done=True):
        t = self.get_task(tid)
        if not t:
            raise KeyError(tid)
        with self.tx():
            self.conn.execute("UPDATE tasks SET done=?, completed_at=? WHERE id=?",
                              (1 if done else 0, now() if done else None, tid))
        if done:
            self.touch_activity(t["project_id"], "task_done", t["title"])
        return t

    def get_task(self, tid):
        r = self.conn.execute("SELECT t.*, p.name AS project_name FROM tasks t JOIN projects p ON p.id=t.project_id "
                              "WHERE t.id=?", (tid,)).fetchone()
        return dict(r) if r else None

    def delete_task(self, tid):
        self.conn.execute("DELETE FROM tasks WHERE id=?", (tid,))

    def list_tasks(self, pid=None, pending_only=True, limit=None):
        sql = ("SELECT t.*, p.name AS project_name, p.status AS project_status FROM tasks t "
               "JOIN projects p ON p.id=t.project_id WHERE 1=1")
        args = []
        if pid is not None:
            sql += " AND t.project_id=?"
            args.append(pid)
        else:
            sql += " AND p.status NOT IN ('archived','completed')"
        if pending_only:
            sql += " AND t.done=0"
        sql += " ORDER BY t.done, (t.due_at IS NULL), t.due_at, t.priority DESC, t.sort_order, t.id"
        if limit:
            sql += f" LIMIT {int(limit)}"
        return [dict(r) for r in self.conn.execute(sql, args)]

    # -- ideas ----------------------------------------------------------
    def add_idea(self, text, project_id=None, source="manual"):
        text = clean(text, 5000)
        if not text:
            raise ValueError("Idea text is required")
        cur = self.conn.execute("INSERT INTO ideas(text,project_id,source,created_at) VALUES(?,?,?,?)",
                                (text, project_id, clean(source, 30, True) or "manual", now()))
        if project_id:
            self.touch_activity(project_id, "idea", text[:120])
        return cur.lastrowid

    def list_ideas(self, limit=50, include_archived=False):
        sql = "SELECT i.*, p.name AS project_name FROM ideas i LEFT JOIN projects p ON p.id=i.project_id"
        if not include_archived:
            sql += " WHERE i.archived=0"
        sql += " ORDER BY i.created_at DESC LIMIT ?"
        return [dict(r) for r in self.conn.execute(sql, (limit,))]

    def archive_idea(self, iid, archived=True):
        self.conn.execute("UPDATE ideas SET archived=? WHERE id=?", (1 if archived else 0, iid))

    def delete_idea(self, iid):
        self.conn.execute("DELETE FROM ideas WHERE id=?", (iid,))

    def idea_to_project(self, iid):
        r = self.conn.execute("SELECT * FROM ideas WHERE id=?", (iid,)).fetchone()
        if not r:
            raise KeyError(iid)
        text = r["text"]
        first = text.split("\n", 1)[0]
        name = first[:80] if len(first) <= 80 else first[:77] + "…"
        pid = self.create_project(name, description=text, status="idea", source_platform="manual")
        self.conn.execute("UPDATE ideas SET project_id=?, archived=1 WHERE id=?", (pid, iid))
        return pid

    # -- reminders ------------------------------------------------------
    def add_reminder(self, title, kind, message="", project_id=None, task_id=None, at=None,
                     time_of_day=None, days=None, interval_minutes=None, priority=2):
        from .schedule_util import next_fire
        title = clean(title, 200, single_line=True)
        if not title:
            raise ValueError("Reminder title is required")
        if kind not in ("once", "daily", "weekly", "interval"):
            raise ValueError("Unknown reminder kind")
        r = {"kind": kind, "at": int(at) if at else None, "time_of_day": time_of_day,
             "days": json.dumps(sorted({int(d) for d in (days or []) if 0 <= int(d) <= 6})) if days is not None else None,
             "interval_minutes": int(interval_minutes) if interval_minutes else None}
        if kind == "once" and not r["at"]:
            raise ValueError("A one-time reminder needs a time")
        if kind in ("daily", "weekly") and not time_of_day:
            raise ValueError("A recurring reminder needs a time of day")
        if kind == "weekly" and not json.loads(r["days"] or "[]"):
            raise ValueError("A weekly reminder needs at least one weekday")
        if kind == "interval" and (not r["interval_minutes"] or r["interval_minutes"] < 5):
            raise ValueError("Interval must be at least 5 minutes")
        t = now()
        nf = next_fire(r, t - 1)
        cur = self.conn.execute(
            "INSERT INTO reminders(title,message,kind,project_id,task_id,at,time_of_day,days,interval_minutes,"
            "next_fire_at,priority,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (title, clean(message, 1000), kind, project_id, task_id, r["at"], time_of_day, r["days"],
             r["interval_minutes"], nf, max(1, min(4, int(priority))), t))
        return cur.lastrowid

    def list_reminders(self, include_disabled=True):
        sql = ("SELECT r.*, p.name AS project_name, t.title AS task_title FROM reminders r "
               "LEFT JOIN projects p ON p.id=r.project_id LEFT JOIN tasks t ON t.id=r.task_id")
        if not include_disabled:
            sql += " WHERE r.enabled=1"
        sql += " ORDER BY r.enabled DESC, r.next_fire_at IS NULL, r.next_fire_at"
        return [dict(r) for r in self.conn.execute(sql)]

    def get_reminder(self, rid):
        r = self.conn.execute("SELECT * FROM reminders WHERE id=?", (rid,)).fetchone()
        return dict(r) if r else None

    def set_reminder_enabled(self, rid, enabled):
        from .schedule_util import next_fire
        r = self.get_reminder(rid)
        if not r:
            return
        nf = next_fire(r, now()) if enabled else r["next_fire_at"]
        self.conn.execute("UPDATE reminders SET enabled=?, next_fire_at=? WHERE id=?", (1 if enabled else 0, nf, rid))

    def reminder_fired(self, rid, at):
        from .schedule_util import next_fire
        r = self.get_reminder(rid)
        if not r:
            return
        nf = next_fire(r, at)
        enabled = 1 if nf else 0
        self.conn.execute("UPDATE reminders SET last_fired_at=?, next_fire_at=?, snoozed_until=NULL, enabled=? WHERE id=?",
                          (at, nf, enabled if r["kind"] == "once" else r["enabled"], rid))

    def snooze_reminder(self, rid, until):
        self.conn.execute("UPDATE reminders SET snoozed_until=? WHERE id=?", (int(until), rid))

    def delete_reminder(self, rid):
        self.conn.execute("DELETE FROM reminders WHERE id=?", (rid,))

    # -- notifications --------------------------------------------------
    def notification_by_key(self, key):
        r = self.conn.execute("SELECT * FROM notifications WHERE dedupe_key=?", (key,)).fetchone()
        return dict(r) if r else None

    def record_notification(self, key, kind, message, personality, level=1, project_id=None,
                            reminder_id=None, task_id=None, at=None):
        at = at or now()
        existing = self.notification_by_key(key)
        if existing:
            self.conn.execute("UPDATE notifications SET status='shown', shown_at=?, message=?, personality=?, "
                              "snooze_until=NULL, responded_at=NULL, times_shown=times_shown+1 WHERE id=?",
                              (at, message, personality, existing["id"]))
            return existing["id"]
        cur = self.conn.execute(
            "INSERT INTO notifications(dedupe_key,kind,level,project_id,reminder_id,task_id,message,personality,"
            "status,created_at,shown_at) VALUES(?,?,?,?,?,?,?,?,'shown',?,?)",
            (key, kind, level, project_id, reminder_id, task_id, message, personality, at, at))
        return cur.lastrowid

    def get_notification(self, nid):
        r = self.conn.execute("SELECT n.*, p.name AS project_name FROM notifications n "
                              "LEFT JOIN projects p ON p.id=n.project_id WHERE n.id=?", (nid,)).fetchone()
        return dict(r) if r else None

    def set_notification_status(self, nid, status, snooze_until=None):
        self.conn.execute("UPDATE notifications SET status=?, responded_at=?, snooze_until=? WHERE id=?",
                          (status, now(), int(snooze_until) if snooze_until else None, nid))

    def list_notifications(self, limit=200, since=None):
        sql = ("SELECT n.*, p.name AS project_name FROM notifications n LEFT JOIN projects p ON p.id=n.project_id")
        args = []
        if since:
            sql += " WHERE n.shown_at >= ?"
            args.append(since)
        sql += " ORDER BY n.shown_at DESC LIMIT ?"
        args.append(limit)
        return [dict(r) for r in self.conn.execute(sql, args)]

    def unanswered_notifications(self):
        return [dict(r) for r in self.conn.execute(
            "SELECT n.*, p.name AS project_name FROM notifications n LEFT JOIN projects p ON p.id=n.project_id "
            "WHERE n.status IN ('shown','ignored') ORDER BY n.shown_at DESC")]

    def count_shown_since(self, since):
        return self.conn.execute("SELECT COUNT(*) FROM notifications WHERE shown_at >= ? AND kind != 'reaction'",
                                 (since,)).fetchone()[0]

    def last_shown_at(self):
        r = self.conn.execute("SELECT MAX(shown_at) FROM notifications WHERE kind != 'reaction'").fetchone()
        return r[0] or 0

    def recent_ignored(self, since):
        return self.conn.execute("SELECT COUNT(*) FROM notifications WHERE status='ignored' AND shown_at >= ?",
                                 (since,)).fetchone()[0]

    # -- activity, sessions, captures -----------------------------------
    def log_activity(self, pid, kind, detail="", at=None):
        self.conn.execute("INSERT INTO activity(project_id,at,kind,detail) VALUES(?,?,?,?)",
                          (pid, at or now(), kind, clean(detail, 500, True)))

    def list_activity(self, pid=None, limit=100):
        sql = "SELECT a.*, p.name AS project_name FROM activity a LEFT JOIN projects p ON p.id=a.project_id"
        args = []
        if pid is not None:
            sql += " WHERE a.project_id=?"
            args.append(pid)
        sql += " ORDER BY a.at DESC, a.id DESC LIMIT ?"
        args.append(limit)
        return [dict(r) for r in self.conn.execute(sql, args)]

    def last_any_activity(self):
        r = self.conn.execute("SELECT MAX(last_activity_at) FROM projects WHERE status IN "
                              "('idea','planned','in_progress','paused')").fetchone()
        return r[0]

    def start_session(self, pid):
        active = self.active_session()
        if active and active["project_id"] == pid:
            return active["id"]
        if active:
            self.stop_session()
        cur = self.conn.execute("INSERT INTO sessions(project_id,started_at) VALUES(?,?)", (pid, now()))
        return cur.lastrowid

    def stop_session(self):
        a = self.active_session()
        if not a:
            return None
        t = now()
        self.conn.execute("UPDATE sessions SET ended_at=? WHERE id=?", (t, a["id"]))
        self.touch_activity(a["project_id"], "session", f"{max(1, (t - a['started_at']) // 60)} min")
        return a

    def active_session(self):
        r = self.conn.execute("SELECT s.*, p.name AS project_name FROM sessions s JOIN projects p ON p.id=s.project_id "
                              "WHERE s.ended_at IS NULL ORDER BY s.started_at DESC LIMIT 1").fetchone()
        return dict(r) if r else None

    def add_capture(self, project_id, platform, url, title, raw_text):
        self.conn.execute("INSERT INTO captures(project_id,platform,url,title,raw_text,created_at) VALUES(?,?,?,?,?,?)",
                          (project_id, clean(platform, 30, True), clean_url(url), clean(title, 300, True),
                           clean(raw_text, 400_000), now()))

    def list_captures(self, pid):
        return [dict(r) for r in self.conn.execute(
            "SELECT id, platform, url, title, created_at, length(raw_text) AS size FROM captures "
            "WHERE project_id=? ORDER BY created_at DESC", (pid,))]

    def get_capture(self, cid):
        r = self.conn.execute("SELECT * FROM captures WHERE id=?", (cid,)).fetchone()
        return dict(r) if r else None

    # -- AI conversations ---------------------------------------------------
    def get_conversation(self, cid):
        r = self.conn.execute("SELECT c.*, p.name AS project_name FROM conversations c "
                              "LEFT JOIN projects p ON p.id=c.project_id WHERE c.id=?", (cid,)).fetchone()
        return dict(r) if r else None

    def conversation_by_key(self, key):
        r = self.conn.execute("SELECT * FROM conversations WHERE conv_key=?", (key,)).fetchone()
        return dict(r) if r else None

    def upsert_conversation(self, platform, key, url, title="", last_visit=None, visit_days=None,
                            first_seen=None, messages=None, chash=None, score=None, source="history",
                            initial_status="inbox"):
        """Insert or update; returns (row, created). Never downgrades data (titles, content, visits)."""
        t = now()
        title = clean(title, 300, True)
        url = clean_url(url)
        old = self.conversation_by_key(key)
        with self.tx():
            if old is None:
                # a project created earlier from this link claims the conversation
                pid = self.conn.execute("SELECT id FROM projects WHERE conversation_url=? ORDER BY id LIMIT 1",
                                        (url,)).fetchone()
                status = "linked" if pid else initial_status
                self.conn.execute(
                    "INSERT INTO conversations(platform,conv_key,url,title,first_seen,last_visit,visit_days,status,"
                    "project_id,messages,message_count,content_hash,synced_at,project_score,source) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (platform, key, url, title, int(first_seen or last_visit or t), int(last_visit or t),
                     int(visit_days or 1), status, pid[0] if pid else None,
                     json.dumps(messages, ensure_ascii=False) if messages else None,
                     len(messages or []), chash or "", t if messages else None, int(score or 0), source))
            else:
                sets, args = [], []
                if title and (source == "extension" or not old["title"]):
                    sets.append("title=?")
                    args.append(title)
                if last_visit and last_visit > old["last_visit"]:
                    sets.append("last_visit=?")
                    args.append(int(last_visit))
                if visit_days and visit_days > old["visit_days"]:
                    sets.append("visit_days=?")
                    args.append(int(visit_days))
                if first_seen and first_seen < old["first_seen"]:
                    sets.append("first_seen=?")
                    args.append(int(first_seen))
                if messages and chash != old["content_hash"]:
                    sets += ["messages=?", "message_count=?", "content_hash=?", "synced_at=?", "project_score=?",
                             "source='extension'"]
                    args += [json.dumps(messages, ensure_ascii=False), len(messages), chash or "", t, int(score or 0)]
                if old["status"] == "old" and last_visit and last_visit > old["last_visit"] and initial_status == "inbox":
                    sets.append("status='inbox'")      # an old chat you came back to
                if sets:
                    self.conn.execute(f"UPDATE conversations SET {','.join(sets)} WHERE id=?", [*args, old["id"]])
        return self.conversation_by_key(key), old is None

    def list_conversations(self, statuses=None, limit=500, q=None):
        sql = ("SELECT c.id, c.platform, c.url, c.title, c.first_seen, c.last_visit, c.visit_days, c.status, "
               "c.project_id, c.message_count, c.synced_at, c.project_score, p.name AS project_name "
               "FROM conversations c LEFT JOIN projects p ON p.id=c.project_id WHERE 1=1")
        args = []
        if statuses:
            sql += f" AND c.status IN ({','.join('?' for _ in statuses)})"
            args += list(statuses)
        if q:
            sql += " AND lower(c.title) LIKE ?"
            args.append(f"%{q.strip().lower()}%")
        sql += " ORDER BY c.last_visit DESC LIMIT ?"
        args.append(limit)
        return [dict(r) for r in self.conn.execute(sql, args)]

    def set_conversation_status(self, cid, status):
        if status not in ("inbox", "ignored", "old", "linked"):
            raise ValueError("bad status")
        self.conn.execute("UPDATE conversations SET status=? WHERE id=?", (status, cid))

    def link_conversation(self, cid, pid):
        with self.tx():
            if pid:
                self.conn.execute("UPDATE conversations SET status='linked', project_id=? WHERE id=?", (pid, cid))
                c = self.get_conversation(cid)
                self.log_activity(pid, "chat_linked", c["title"] if c else "")
            else:
                self.conn.execute("UPDATE conversations SET status='inbox', project_id=NULL WHERE id=?", (cid,))

    def link_conversations_by_url(self, pid, url):
        if url:
            self.conn.execute("UPDATE conversations SET status='linked', project_id=? WHERE url=? AND project_id IS NULL",
                              (pid, clean_url(url)))

    def upsert_capture(self, project_id, platform, url, title, raw_text):
        """Keep one up-to-date transcript per (project, conversation)."""
        r = self.conn.execute("SELECT id FROM captures WHERE project_id=? AND url=? ORDER BY id DESC LIMIT 1",
                              (project_id, clean_url(url))).fetchone()
        if r:
            self.conn.execute("UPDATE captures SET raw_text=?, title=?, created_at=? WHERE id=?",
                              (clean(raw_text, 400_000), clean(title, 300, True), now(), r[0]))
        else:
            self.add_capture(project_id, platform, url, title, raw_text)

    def stats(self):
        c = self.conn
        return {
            "projects": c.execute("SELECT COUNT(*) FROM projects WHERE status != 'archived'").fetchone()[0],
            "in_progress": c.execute("SELECT COUNT(*) FROM projects WHERE status='in_progress'").fetchone()[0],
            "open_tasks": c.execute("SELECT COUNT(*) FROM tasks t JOIN projects p ON p.id=t.project_id "
                                    "WHERE t.done=0 AND p.status NOT IN ('archived','completed')").fetchone()[0],
            "ideas": c.execute("SELECT COUNT(*) FROM ideas WHERE archived=0").fetchone()[0],
            "completed": c.execute("SELECT COUNT(*) FROM projects WHERE status='completed'").fetchone()[0],
            "new_chats": c.execute("SELECT COUNT(*) FROM conversations WHERE status='inbox'").fetchone()[0],
        }


class _Tx:
    """Re-entrant transaction helper (BEGIN IMMEDIATE on the outermost level)."""

    def __init__(self, conn):
        self.conn = conn
        self.outer = False

    def __enter__(self):
        if not self.conn.in_transaction:
            self.conn.execute("BEGIN IMMEDIATE")
            self.outer = True
        return self.conn

    def __exit__(self, et, ev, tb):
        if self.outer:
            if et is None:
                self.conn.execute("COMMIT")
            else:
                self.conn.execute("ROLLBACK")
        return False


def smart_score(p, t=None):
    """How strongly the companion should suggest a project right now."""
    t = t or now()
    if p["status"] in ("completed", "archived"):
        return -1000
    s = p["priority"] * 10
    s += {"in_progress": 18, "planned": 10, "paused": 4, "idea": 0}.get(p["status"], 0)
    s += 25 if p.get("pinned") else 0
    if p.get("deadline"):
        days = (p["deadline"] - t) / 86400
        if days < 0:
            s += 30
        elif days < 14:
            s += 28 - days * 2
    hours_idle = max(0, (t - (p.get("last_activity_at") or t)) / 3600)
    s += min(hours_idle, 96) / 8
    if p.get("snoozed_until") and p["snoozed_until"] > t:
        s -= 40
    return s
