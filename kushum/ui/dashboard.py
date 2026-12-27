"""KushumPulse dashboard: GTK4 + Libadwaita project manager, and the quick-capture window.

Usage: kushum-dashboard [--page today|projects|project|new-project|tasks|reminders|new-reminder|
                         ideas|history|import|settings] [--project ID] [--quick-capture]
"""
import argparse
import json
import sys
import time

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from .. import BUS_NAME, INTERFACE, OBJECT_PATH, __version__, db, log, paths  # noqa: E402
from ..personality import greeting_word  # noqa: E402
from .common import (BackendClient, DateTimeButton, ago, confirm, esc, fmt_dt, label, toast, until)  # noqa: E402

L = log.get("dashboard")
APP_ID = "io.github.kushum.Dashboard"

STATUS_COLORS = {"idea": "#b58cff", "planned": "#62a0ea", "in_progress": "#57e389", "paused": "#f8e45c",
                 "completed": "#9a9996", "archived": "#77767b"}
SECTIONS = [
    ("today", "Today", "starred-symbolic"),
    ("projects", "Projects", "folder-symbolic"),
    ("chats", "AI chats", "chat-message-new-symbolic"),
    ("tasks", "Tasks", "object-select-symbolic"),
    ("reminders", "Reminders", "alarm-symbolic"),
    ("ideas", "Ideas", "dialog-information-symbolic"),
    ("history", "History", "document-open-recent-symbolic"),
    ("import", "Import", "document-send-symbolic"),
    ("settings", "Settings", "emblem-system-symbolic"),
]
SORTS = [("smart", "Smart (what needs you)"), ("activity", "Recently active"), ("stale", "Neglected first"),
         ("priority", "Priority"), ("deadline", "Deadline"), ("updated", "Recently edited"),
         ("created", "Newest"), ("name", "Name"), ("status", "Status")]
FILTERS = [("active", "Active"), ("all", "All (not archived)"), *[(s, db.STATUS_LABELS[s]) for s in db.STATUSES]]

CSS = """
/* Kushum's look: the same violet glass as the floating companion.
   Colours come from libadwaita variables, so light, dark and high contrast still work. */
:root {
  --kushum-violet: #9b6bff;
  --kushum-pink: #ff7aa8;
  --accent-bg-color: #8a5cf6;
  --accent-color: oklab(from var(--accent-bg-color) var(--standalone-color-oklab));
}
window.kushum-dashboard .kushum-content {
  background-image:
    radial-gradient(circle at 92% -10%, alpha(#ff7aa8, 0.16), transparent 42%),
    radial-gradient(circle at 0% 110%, alpha(#9b6bff, 0.18), transparent 48%);
}
window.kushum-dashboard .navigation-sidebar row:selected {
  background-color: alpha(#9b6bff, 0.22);
}
.kushum-avatar { border-radius: 999px; }
.kushum-avatar-disc {
  border-radius: 999px;
  padding: 6px;
  background-image: radial-gradient(circle, alpha(white, 0.55), alpha(#c9b0ff, 0.30) 55%, transparent 72%);
  box-shadow: 0 0 0 1px alpha(white, 0.35), 0 6px 22px alpha(#7b4dff, 0.28);
}
.kushum-hero {
  padding: 18px 22px;
  border-radius: 22px;
  background-image: linear-gradient(120deg, alpha(#9b6bff, 0.26), alpha(#ff7aa8, 0.16));
  box-shadow: inset 0 1px alpha(white, 0.28), 0 1px 3px alpha(black, 0.10);
  border: 1px solid alpha(white, 0.16);
}
.status-dot { font-size: 18px; }
.hero-title { font-size: 22pt; font-weight: 800; }
.hero-sub { font-size: 12pt; }
.stat-num { font-size: 20pt; font-weight: 800; }
.stat-card { padding: 12px 16px; border-radius: 14px; }
.session-banner {
  padding: 10px 14px; border-radius: 16px;
  background-image: linear-gradient(90deg, alpha(#9b6bff, 0.24), alpha(#ff7aa8, 0.14));
  border: 1px solid alpha(white, 0.14);
}
.kushum-actions button {
  border-radius: 14px;
  padding: 10px 8px;
  background-color: alpha(currentColor, 0.06);
  border: 1px solid alpha(currentColor, 0.08);
}
.kushum-actions button:hover { background-color: alpha(#9b6bff, 0.18); }
window.kushum-dashboard .boxed-list,
window.kushum-dashboard .boxed-list-separate > row {
  border-radius: 16px;
  box-shadow: 0 0 0 1px alpha(currentColor, 0.06), 0 2px 10px alpha(#5b2dbf, 0.07);
}
.qc-window { border-radius: 18px; }
"""


def _ignore(conn, res):
    try:
        conn.call_finish(res)
    except GLib.Error as e:
        L.info("backend not reachable: %s", e.message)


def status_dot(status):
    lab = Gtk.Label(valign=Gtk.Align.CENTER)
    lab.set_markup(f"<span foreground='{STATUS_COLORS.get(status, '#999')}'>●</span>")
    lab.add_css_class("status-dot")
    lab.set_tooltip_text(db.STATUS_LABELS.get(status, status))
    return lab


def avatar_widget(size=64):
    f = paths.sprites_dir() / "icon.png"
    if not f.exists():
        f = paths.sprites_dir() / "base.png"
    if f.exists():
        img = Gtk.Image.new_from_file(str(f))
    else:
        img = Gtk.Image.new_from_icon_name("face-smile-symbolic")
    img.set_pixel_size(size)
    img.add_css_class("kushum-avatar")
    return img


def project_subtitle(p):
    bits = [db.STATUS_LABELS.get(p["status"], p["status"]), db.PRIORITY_LABELS.get(p["priority"], "")]
    if p.get("category"):
        bits.append(p["category"])
    if p.get("deadline"):
        bits.append(f"due {until(p['deadline'])}")
    bits.append(f"active {ago(p['last_activity_at'])}")
    nxt = p.get("first_task") or p.get("next_action")
    s = " · ".join(b for b in bits if b)
    if nxt:
        s += f"\nNext: {nxt}"
    return esc(s)


def clear(box):
    while (c := box.get_first_child()) is not None:
        box.remove(c)


def boxed_list():
    lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
    lb.add_css_class("boxed-list")
    return lb


def flat_button(icon, tip, cb):
    b = Gtk.Button(icon_name=icon, valign=Gtk.Align.CENTER, tooltip_text=tip)
    b.add_css_class("flat")
    b.connect("clicked", lambda *_: cb())
    return b


class Section(Adw.NavigationPage):
    """Base class for top-level pages with a scrolled, clamped body."""

    def __init__(self, win, key, title):
        super().__init__(title=title, tag=key)
        self.win = win
        self.store = win.store
        self.tv = Adw.ToolbarView()
        self.header = Adw.HeaderBar()
        self.tv.add_top_bar(self.header)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=18, margin_bottom=24,
                            margin_start=12, margin_end=12)
        clamp = Adw.Clamp(maximum_size=860, child=self.body)
        sw = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER, child=clamp)
        self.tv.set_content(sw)
        self.set_child(self.tv)

    def group(self, title, description=None, suffix=None):
        g = Adw.PreferencesGroup(title=title)
        if description:
            g.set_description(description)
        if suffix:
            g.set_header_suffix(suffix)
        self.body.append(g)
        return g

    def project_row(self, p, show_start=True):
        row = Adw.ActionRow(title=esc(p["name"]), subtitle=project_subtitle(p), activatable=True)
        row.set_subtitle_lines(2)
        row.add_prefix(status_dot(p["status"]))
        if show_start and p["status"] not in ("completed", "archived"):
            row.add_suffix(flat_button("media-playback-start-symbolic", "Start working",
                                       lambda pid=p["id"]: self.win.start_project(pid)))
        row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        row.connect("activated", lambda *_: self.win.open_project(p["id"]))
        return row


# ---------------------------------------------------------------------------
class TodayPage(Section):
    def __init__(self, win):
        super().__init__(win, "today", "Today")

    def refresh(self):
        clear(self.body)
        s = self.store
        t = int(time.time())
        hero = Gtk.Box(spacing=18)
        hero.add_css_class("kushum-hero")
        disc = Gtk.Box(valign=Gtk.Align.CENTER)
        disc.add_css_class("kushum-avatar-disc")
        disc.append(avatar_widget(88))
        hero.append(disc)
        txt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, spacing=4)
        name = self.win.cfg.get("user_name") or ""
        txt.append(label(f"{greeting_word(t)}{', ' + name if name else ''}!", "hero-title"))
        st = s.stats()
        txt.append(label(f"{st['in_progress']} in progress · {st['open_tasks']} open tasks · {st['ideas']} ideas",
                         "hero-sub dim-label"))
        hero.append(txt)
        self.body.append(hero)

        sess = s.active_session()
        if sess:
            bb = Gtk.Box(spacing=12)
            bb.add_css_class("session-banner")
            bb.append(Gtk.Image(icon_name="media-record-symbolic"))
            bb.append(label(f"Working on <b>{esc(sess['project_name'])}</b> for "
                            f"{max(1, (t - sess['started_at']) // 60)} min", markup=True, wrap=True))
            sp = Gtk.Box(hexpand=True)
            bb.append(sp)
            stop = Gtk.Button(label="Stop session")
            stop.connect("clicked", lambda *_: self.win.stop_session())
            bb.append(stop)
            self.body.append(bb)

        actions = Gtk.Box(spacing=8, homogeneous=True)
        actions.add_css_class("kushum-actions")
        for text, icon, cb in (("New project", "list-add-symbolic", lambda: self.win.open_new_project()),
                               ("Capture idea", "document-edit-symbolic", lambda: self.win.show_section("ideas", focus=True)),
                               ("Reminder", "alarm-symbolic", lambda: self.win.open_reminder_dialog()),
                               ("Import chat", "document-send-symbolic", lambda: self.win.show_section("import"))):
            b = Gtk.Button()
            b.set_child(Adw.ButtonContent(icon_name=icon, label=text))
            b.connect("clicked", lambda *_b, f=cb: f())
            actions.append(b)
        self.body.append(actions)

        nc = st.get("new_chats", 0)
        if nc:
            g = self.group("From your AI chats")
            row = Adw.ActionRow(title=f"{nc} new ChatGPT / Claude / Gemini conversation{'s' if nc != 1 else ''}",
                                subtitle="Found in Firefox. Turn the promising ones into projects.", activatable=True)
            row.add_prefix(Gtk.Image(icon_name="chat-message-new-symbolic"))
            row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            row.connect("activated", lambda *_: self.win.show_section("chats"))
            g.add(row)

        pending = s.unanswered_notifications()[:4]
        if pending:
            g = self.group("Waiting for you")
            for n in pending:
                row = Adw.ActionRow(title=esc(n["message"]), subtitle=esc(f"{n.get('project_name') or ''} · {ago(n['shown_at'])}"))
                row.set_title_lines(3)
                if n.get("project_id"):
                    row.add_suffix(flat_button("media-playback-start-symbolic", "Start",
                                               lambda pid=n["project_id"], nid=n["id"]: self.win.start_project(pid, nid)))
                row.add_suffix(flat_button("alarm-symbolic", "Snooze 1 hour",
                                           lambda nid=n["id"]: self.win.act("snooze", notification_id=nid, minutes=60)))
                row.add_suffix(flat_button("window-close-symbolic", "Dismiss",
                                           lambda nid=n["id"]: self.win.act("dismiss", notification_id=nid, quiet=True)))
                g.add(row)

        focus = s.list_projects(statuses=db.ACTIVE_STATUSES, sort="smart", limit=6)
        g = self.group("Focus", "What deserves your attention, by priority, deadlines and neglect.")
        if not focus:
            g.add(Adw.ActionRow(title="No projects yet", subtitle="Add one, or capture it from a ChatGPT/Claude/Gemini chat."))
        for p in focus:
            g.add(self.project_row(p))

        tasks = [x for x in s.list_tasks(limit=40) if x["due_at"]][:6] or s.list_tasks(limit=6)
        if tasks:
            g = self.group("Next tasks")
            for tk in tasks:
                g.add(self.win.task_row(tk))

        rems = [r for r in s.list_reminders(include_disabled=False) if r["next_fire_at"]][:5]
        if rems:
            g = self.group("Upcoming reminders")
            for r in rems:
                g.add(Adw.ActionRow(title=esc(r["title"]),
                                    subtitle=esc(f"{until(r['next_fire_at'])}{' · ' + r['project_name'] if r['project_name'] else ''}")))

        ideas = s.list_ideas(limit=4)
        if ideas:
            g = self.group("Recent ideas")
            for i in ideas:
                row = Adw.ActionRow(title=esc(i["text"][:200]), subtitle=ago(i["created_at"]))
                row.set_title_lines(2)
                g.add(row)


# ---------------------------------------------------------------------------
class ProjectsPage(Section):
    def __init__(self, win):
        super().__init__(win, "projects", "Projects")
        self.search = Gtk.SearchEntry(placeholder_text="Search projects, notes and tasks", width_chars=30)
        self.search.connect("search-changed", lambda *_: self.refresh())
        self.header.set_title_widget(self.search)
        add = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="New project (Ctrl+N)")
        add.connect("clicked", lambda *_: self.win.open_new_project())
        self.header.pack_end(add)

        bar = Gtk.Box(spacing=8)
        self.filter = Gtk.DropDown.new_from_strings([f[1] for f in FILTERS])
        self.filter.connect("notify::selected", lambda *_: self.refresh())
        self.cat_keys = [None]
        self.category = Gtk.DropDown.new_from_strings(["All categories"])
        self.category.connect("notify::selected", lambda *_: self.refresh())
        self.sort = Gtk.DropDown.new_from_strings([x[1] for x in SORTS])
        self.sort.connect("notify::selected", lambda *_: self.refresh())
        self.prio = Gtk.DropDown.new_from_strings(["Any priority", "Medium+", "High+", "Critical"])
        self.prio.connect("notify::selected", lambda *_: self.refresh())
        for w, tip in ((self.filter, "Status"), (self.category, "Category"), (self.prio, "Priority"), (self.sort, "Sort")):
            w.set_tooltip_text(tip)
            bar.append(w)
        self.count = label("", "dim-label")
        self.count.set_hexpand(True)
        self.count.set_xalign(1)
        bar.append(self.count)
        self.list = boxed_list()
        self.empty = Adw.StatusPage(icon_name="folder-symbolic", title="No projects match", visible=False)
        self.empty.add_css_class("compact")
        self._outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._outer.append(bar)
        self._outer.append(self.list)
        self._outer.append(self.empty)
        self.body.append(self._outer)
        self._refreshing = False

    def _sync_categories(self):
        cats = self.store.categories()
        if [None, *cats] == self.cat_keys:
            return
        cur = self.cat_keys[self.category.get_selected()] if self.category.get_selected() < len(self.cat_keys) else None
        self.cat_keys = [None, *cats]
        self._refreshing = True
        self.category.set_model(Gtk.StringList.new(["All categories", *cats]))
        self.category.set_selected(self.cat_keys.index(cur) if cur in self.cat_keys else 0)
        self._refreshing = False

    def refresh(self):
        if self._refreshing:
            return
        self._sync_categories()
        fk = FILTERS[self.filter.get_selected()][0]
        statuses = db.ACTIVE_STATUSES if fk == "active" else None if fk == "all" else (fk,)
        cat = self.cat_keys[self.category.get_selected()] if self.category.get_selected() < len(self.cat_keys) else None
        prio = [None, 2, 3, 4][self.prio.get_selected()]
        rows = self.store.list_projects(q=self.search.get_text().strip() or None, statuses=statuses, category=cat,
                                        priority=prio, sort=SORTS[self.sort.get_selected()][0])
        clear(self.list)
        for p in rows:
            self.list.append(self.project_row(p))
        self.list.set_visible(bool(rows))
        self.empty.set_visible(not rows)
        if not rows and not self.search.get_text() and fk == "active":
            self.empty.set_title("No projects yet")
            self.empty.set_description("Press + to add one, or import a ChatGPT / Claude / Gemini conversation.")
        else:
            self.empty.set_title("No projects match")
            self.empty.set_description("")
        self.count.set_text(f"{len(rows)} project{'s' if len(rows) != 1 else ''}")


# ---------------------------------------------------------------------------
CHAT_FILTERS = [("inbox", "New"), ("linked", "In projects"), ("ignored", "Not projects"), ("old", "Older")]


class ChatsPage(Section):
    """Conversations found automatically in Firefox (history + the KushumPulse extension)."""

    def __init__(self, win):
        super().__init__(win, "chats", "AI chats")
        self.search = Gtk.SearchEntry(placeholder_text="Search chat titles", width_chars=26)
        self.search.connect("search-changed", lambda *_: self.refresh())
        self.header.set_title_widget(self.search)
        scan = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Check Firefox for new chats now")
        scan.connect("clicked", lambda *_: self._scan())
        self.header.pack_end(scan)
        self.filter = Adw.ToggleGroup()
        for key, lab in CHAT_FILTERS:
            self.filter.add(Adw.Toggle(name=key, label=lab))
        self.filter.set_active_name("inbox")
        self.filter.connect("notify::active-name", lambda *_: self.refresh())
        self.info = label("", "dim-label", wrap=True)
        self.list = boxed_list()
        self.empty = Adw.StatusPage(icon_name="chat-message-new-symbolic", visible=False)
        self.empty.add_css_class("compact")
        top = Gtk.Box(spacing=12)
        top.append(self.filter)
        self.body.append(top)
        self.body.append(self.info)
        self.body.append(self.list)
        self.body.append(self.empty)

    def _scan(self):
        r = self.win.backend.action("scan_chats")
        toast(self, "Checked Firefox for new chats" if r.get("ok") else "KushumPulse isn't running")
        self.win.changed(notify=False, delay=300)

    def refresh(self):
        from .. import chats
        status = self.filter.get_active_name() or "inbox"
        rows = self.store.list_conversations(statuses=(status,), limit=400, q=self.search.get_text().strip() or None)
        if status == "inbox":
            rows.sort(key=lambda c: (not chats.looks_like_project(c), -c["last_visit"]))
        counts = {k: self.store.conn.execute("SELECT COUNT(*) FROM conversations WHERE status=?", (k,)).fetchone()[0]
                  for k, _ in CHAT_FILTERS}
        watch = self.win.cfg.get("firefox", {}).get("history_watch", True)
        self.info.set_text(
            ("Found automatically in your Firefox history and synced by the KushumPulse extension. "
             if watch else "Firefox history watching is off (Settings → AI chats). ")
            + f"{counts['inbox']} new · {counts['linked']} in projects · {counts['ignored']} not projects · "
              f"{counts['old']} older.")
        clear(self.list)
        projects = None
        for c in rows:
            label_ = chats.PLATFORM_LABEL.get(c["platform"], "AI")
            bits = [label_, f"last opened {ago(c['last_visit'])}"]
            if c["visit_days"] > 1:
                bits.append(f"on {c['visit_days']} days")
            if c["synced_at"]:
                bits.append(f"{c['message_count']} messages synced")
            if c.get("project_name"):
                bits.append(f"→ {c['project_name']}")
            title = esc(chats.display_title(c))
            if status == "inbox" and chats.looks_like_project(c):
                title = f"{title}  <span foreground='#8a5cf6'>● looks like a project</span>"
            row = Adw.ActionRow(title=title, subtitle=esc(" · ".join(bits)))
            row.set_title_lines(2)
            if status != "linked":
                b = Gtk.Button(label="Make project", valign=Gtk.Align.CENTER)
                if status == "inbox" and chats.looks_like_project(c):
                    b.add_css_class("suggested-action")
                b.connect("clicked", lambda *_b, cid=c["id"]: self._make(cid))
                row.add_suffix(b)
                if projects is None:
                    projects = self.store.list_projects(sort="name")
                if projects:
                    row.add_suffix(self._link_button(c["id"], projects))
            else:
                row.add_suffix(flat_button("go-next-symbolic", "Open project",
                                           lambda pid=c["project_id"]: pid and self.win.open_project(pid)))
                row.add_suffix(flat_button("edit-clear-symbolic", "Unlink from project",
                                           lambda cid=c["id"]: (self.store.link_conversation(cid, None), self.win.changed())))
            row.add_suffix(flat_button("web-browser-symbolic", "Open in Firefox",
                                       lambda url=c["url"]: Gio.AppInfo.launch_default_for_uri(url, None)))
            if status in ("inbox", "old"):
                row.add_suffix(flat_button("window-close-symbolic", "Not a project",
                                           lambda cid=c["id"]: (self.store.set_conversation_status(cid, "ignored"),
                                                                self.win.changed())))
            elif status == "ignored":
                row.add_suffix(flat_button("edit-undo-symbolic", "Move back to New",
                                           lambda cid=c["id"]: (self.store.set_conversation_status(cid, "inbox"),
                                                                self.win.changed())))
            self.list.append(row)
        self.list.set_visible(bool(rows))
        self.empty.set_visible(not rows)
        self.empty.set_title({"inbox": "No new chats", "linked": "No chats linked to projects yet",
                              "ignored": "Nothing here", "old": "No older chats"}[status])
        self.empty.set_description("New ChatGPT, Claude and Gemini conversations you open in Firefox appear here "
                                   "automatically." if status == "inbox" else "")

    def _link_button(self, cid, projects):
        mb = Gtk.MenuButton(icon_name="insert-link-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Link to a project")
        mb.add_css_class("flat")
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=6, margin_bottom=6,
                      margin_start=6, margin_end=6)
        box.append(label("Link to project", "heading"))
        for p in projects[:30]:
            b = Gtk.Button(label=p["name"])
            b.add_css_class("flat")
            b.get_child().set_xalign(0)
            b.connect("clicked", lambda *_b, pid=p["id"]: (pop.popdown(), self.store.link_conversation(cid, pid),
                                                           toast(self, "Linked: working in this chat now counts as "
                                                                 "progress"), self.win.changed()))
            box.append(b)
        sw = Gtk.ScrolledWindow(child=box, propagate_natural_height=True, max_content_height=360,
                                hscrollbar_policy=Gtk.PolicyType.NEVER)
        pop.set_child(sw)
        mb.set_popover(pop)
        return mb

    def _make(self, cid):
        from .. import chats
        conv = self.store.get_conversation(cid)
        if conv:
            self.win.open_new_project(chats.draft_for(conv))


# ---------------------------------------------------------------------------
class TasksPage(Section):
    def __init__(self, win):
        super().__init__(win, "tasks", "Tasks")
        self.show_done = Gtk.ToggleButton(icon_name="object-select-symbolic", tooltip_text="Show completed")
        self.show_done.connect("toggled", lambda *_: self.refresh())
        self.header.pack_end(self.show_done)

    def refresh(self):
        clear(self.body)
        tasks = self.store.list_tasks(pending_only=not self.show_done.get_active())
        if not tasks:
            self.body.append(Adw.StatusPage(icon_name="object-select-symbolic", title="No open tasks",
                                            description="Add tasks inside a project. The first one becomes its next action."))
            return
        now_ = int(time.time())
        groups = {}
        for tk in tasks:
            if tk["done"]:
                k = "Done"
            elif tk["due_at"] and tk["due_at"] < now_:
                k = "Overdue"
            elif tk["due_at"] and tk["due_at"] < now_ + 86400 * 7:
                k = "Due this week"
            else:
                k = tk["project_name"]
            groups.setdefault(k, []).append(tk)
        order = ["Overdue", "Due this week"]
        for k in order + sorted(k for k in groups if k not in order + ["Done"]) + ["Done"]:
            if k in groups:
                g = self.group(k)
                for tk in groups[k]:
                    g.add(self.win.task_row(tk, show_project=k in ("Overdue", "Due this week", "Done")))


# ---------------------------------------------------------------------------
def describe_reminder(r):
    k = r["kind"]
    if k == "once":
        s = f"Once, {fmt_dt(r['at'])}"
    elif k == "daily":
        s = f"Every day at {r['time_of_day']}"
    elif k == "weekly":
        days = json.loads(r["days"] or "[]")
        s = f"{', '.join(['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'][d] for d in days)} at {r['time_of_day']}"
    else:
        m = r["interval_minutes"] or 0
        s = f"Every {m // 60} h {m % 60} min" if m >= 60 else f"Every {m} min"
    if r.get("project_name"):
        s += f" · {r['project_name']}"
    if r.get("task_title"):
        s += f" · {r['task_title']}"
    if r["enabled"] and r["next_fire_at"]:
        s += f" · next {until(r['next_fire_at'])}"
    elif not r["enabled"]:
        s += " · off"
    return s


class RemindersPage(Section):
    def __init__(self, win):
        super().__init__(win, "reminders", "Reminders")
        add = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="New reminder")
        add.connect("clicked", lambda *_: self.win.open_reminder_dialog())
        self.header.pack_end(add)

    def refresh(self):
        clear(self.body)
        cfg = self.win.cfg
        rc = cfg["reminders"]
        g = self.group("Automatic", "Change these in Settings.")
        g.add(Adw.ActionRow(title="Inactivity", subtitle=(
            f"Gentle after {rc['inactivity_gentle_hours']} h, stronger after {rc['inactivity_strong_hours']} h"
            if rc["inactivity_enabled"] else "Off")))
        g.add(Adw.ActionRow(title="Deadlines", subtitle=(
            "Warn " + ", ".join(f"{h} h" for h in rc["deadline_warn_hours"]) + " before"
            if rc["deadline_enabled"] else "Off")))
        g.add(Adw.ActionRow(title="Daily work session", subtitle=(
            f"{rc['daily_time']}" if rc["daily_enabled"] else "Off")))
        qh = cfg["quiet_hours"]
        g.add(Adw.ActionRow(title="Quiet hours", subtitle=f"{qh['start']}–{qh['end']}" if qh["enabled"] else "Off"))

        rems = self.store.list_reminders()
        g = self.group("Your reminders")
        if not rems:
            g.add(Adw.ActionRow(title="No custom reminders yet", subtitle="Press + to schedule one"))
        for r in rems:
            row = Adw.ActionRow(title=esc(r["title"]), subtitle=esc(describe_reminder(r)))
            if r["message"]:
                row.set_tooltip_text(r["message"])
            sw = Gtk.Switch(active=bool(r["enabled"]), valign=Gtk.Align.CENTER)
            sw.connect("notify::active", lambda w, *_a, rid=r["id"]: (self.store.set_reminder_enabled(rid, w.get_active()),
                                                                      self.win.changed()))
            row.add_suffix(sw)
            row.add_suffix(flat_button("user-trash-symbolic", "Delete reminder",
                                       lambda rid=r["id"]: (self.store.delete_reminder(rid), self.win.changed())))
            g.add(row)


# ---------------------------------------------------------------------------
class IdeasPage(Section):
    def __init__(self, win):
        super().__init__(win, "ideas", "Ideas")
        self.show_archived = Gtk.ToggleButton(icon_name="folder-symbolic", tooltip_text="Show archived ideas")
        self.show_archived.connect("toggled", lambda *_: self.refresh())
        self.header.pack_end(self.show_archived)
        box = Gtk.Box(spacing=8)
        self.entry = Gtk.Entry(placeholder_text="A new idea… (Enter to save)", hexpand=True)
        self.entry.connect("activate", lambda *_: self._add())
        b = Gtk.Button(label="Capture")
        b.add_css_class("suggested-action")
        b.connect("clicked", lambda *_: self._add())
        box.append(self.entry)
        box.append(b)
        self.top = box
        self.listbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.body.append(box)
        self.body.append(self.listbox)

    def focus(self):
        GLib.idle_add(lambda: (self.entry.grab_focus(), False)[1])

    def _add(self):
        text = self.entry.get_text().strip()
        if not text:
            return
        r = self.win.backend.action("capture_idea", text=text, source="dashboard")
        if not r.get("ok"):
            self.store.add_idea(text, source="dashboard")
        self.entry.set_text("")
        toast(self, "Idea saved 💡")
        self.win.changed(notify=not r.get("ok"))

    def refresh(self):
        clear(self.listbox)
        ideas = self.store.list_ideas(limit=500, include_archived=self.show_archived.get_active())
        if not ideas:
            self.listbox.append(Adw.StatusPage(icon_name="dialog-information-symbolic", title="No ideas yet",
                                               description="Capture them here, from the cat (Super+Shift+I), or from a chat."))
            return
        lb = boxed_list()
        for i in ideas:
            sub = f"{ago(i['created_at'])} · {i['source']}"
            if i.get("project_name"):
                sub += f" · {i['project_name']}"
            row = Adw.ActionRow(title=esc(i["text"]), subtitle=esc(sub))
            row.set_title_lines(4)
            if i["archived"]:
                row.add_css_class("dim-label")
            if not i.get("project_id"):
                row.add_suffix(flat_button("folder-new-symbolic", "Turn into a project",
                                           lambda iid=i["id"]: self._promote(iid)))
            row.add_suffix(flat_button("edit-copy-symbolic", "Copy", lambda t=i["text"]: self._copy(t)))
            row.add_suffix(flat_button("folder-symbolic" if not i["archived"] else "edit-undo-symbolic",
                                       "Archive" if not i["archived"] else "Unarchive",
                                       lambda iid=i["id"], a=not i["archived"]: (self.store.archive_idea(iid, a),
                                                                                 self.win.changed())))
            row.add_suffix(flat_button("user-trash-symbolic", "Delete idea",
                                       lambda iid=i["id"]: confirm(self.win, "Delete this idea?", "This can't be undone.",
                                                                   "Delete", True,
                                                                   lambda: (self.store.delete_idea(iid), self.win.changed()))))
            lb.append(row)
        self.listbox.append(lb)

    def _copy(self, text):
        Gdk.Display.get_default().get_clipboard().set(text)
        toast(self, "Copied")

    def _promote(self, iid):
        pid = self.store.idea_to_project(iid)
        self.win.changed()
        self.win.open_project(pid)


# ---------------------------------------------------------------------------
STATUS_TEXT = {"shown": "Shown", "acted": "You started working", "snoozed": "Snoozed", "dismissed": "Dismissed",
               "ignored": "Ignored", "expired": "Expired"}


class HistoryPage(Section):
    def __init__(self, win):
        super().__init__(win, "history", "History")
        self.switcher = Adw.ToggleGroup()
        for name, lab in (("activity", "Project activity"), ("notifications", "Reminders sent")):
            self.switcher.add(Adw.Toggle(name=name, label=lab))
        self.switcher.set_active_name("activity")
        self.switcher.connect("notify::active-name", lambda *_: self.refresh())
        self.header.set_title_widget(self.switcher)

    def refresh(self):
        clear(self.body)
        if self.switcher.get_active_name() == "notifications":
            items = self.store.list_notifications(limit=300)
            if not items:
                self.body.append(Adw.StatusPage(icon_name="alarm-symbolic", title="No reminders sent yet"))
                return
            g = self.group(f"Last {len(items)} reminders")
            for n in items:
                sub = f"{fmt_dt(n['shown_at'])} · {STATUS_TEXT.get(n['status'], n['status'])} · {n['personality']}"
                if n.get("project_name"):
                    sub += f" · {n['project_name']}"
                if n["status"] == "snoozed" and n.get("snooze_until"):
                    sub += f" until {fmt_dt(n['snooze_until'])}"
                row = Adw.ActionRow(title=esc(n["message"]), subtitle=esc(sub))
                row.set_title_lines(3)
                g.add(row)
            return
        items = self.store.list_activity(limit=300)
        if not items:
            self.body.append(Adw.StatusPage(icon_name="document-open-recent-symbolic", title="No activity yet"))
            return
        day = None
        g = None
        for a in items:
            d = time.strftime("%A %d %B %Y", time.localtime(a["at"]))
            if d != day:
                day = d
                g = self.group(d)
            what = a["kind"].replace("_", " ").capitalize() + (f": {a['detail']}" if a["detail"] else "")
            row = Adw.ActionRow(title=esc(a.get("project_name") or "(deleted project)"),
                                subtitle=esc(f"{time.strftime('%H:%M', time.localtime(a['at']))} · {what}"),
                                activatable=bool(a.get("project_name")))
            if a.get("project_name"):
                row.connect("activated", lambda *_r, pid=a["project_id"]: self.win.open_project(pid))
            g.add(row)


# ---------------------------------------------------------------------------
class ReminderDialog(Adw.Dialog):
    KINDS = [("once", "Once"), ("daily", "Every day"), ("weekly", "On weekdays"), ("interval", "Repeating interval")]

    def __init__(self, win, project_id=None, on_done=None):
        super().__init__(title="New reminder", content_width=480)
        self.win = win
        self.on_done = on_done
        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self.close())
        hb.pack_start(cancel)
        save = Gtk.Button(label="Schedule")
        save.add_css_class("suggested-action")
        save.connect("clicked", lambda *_: self._save())
        hb.pack_end(save)
        tv.add_top_bar(hb)
        page = Adw.PreferencesPage()
        g = Adw.PreferencesGroup()
        self.title = Adw.EntryRow(title="Remind me to…")
        g.add(self.title)
        self.message = Adw.EntryRow(title="Message (optional; the cat writes one otherwise)")
        g.add(self.message)
        self.projects = [None, *[(p["id"], p["name"]) for p in win.store.list_projects(sort="name")]]
        self.project = Adw.ComboRow(title="Project", model=Gtk.StringList.new(["None", *[p[1] for p in self.projects[1:]]]))
        if project_id:
            for i, p in enumerate(self.projects):
                if p and p[0] == project_id:
                    self.project.set_selected(i)
        g.add(self.project)
        page.add(g)

        g = Adw.PreferencesGroup(title="When")
        self.kind = Adw.ComboRow(title="Repeat", model=Gtk.StringList.new([k[1] for k in self.KINDS]))
        self.kind.connect("notify::selected", lambda *_: self._sync())
        g.add(self.kind)
        self.at_row = Adw.ActionRow(title="Date &amp; time")
        self.at = DateTimeButton(int(time.time()) + 3600, with_time=True)
        self.at_row.add_suffix(self.at)
        g.add(self.at_row)
        self.time_row = Adw.ActionRow(title="Time")
        self.hh = Gtk.SpinButton.new_with_range(0, 23, 1)
        self.mm = Gtk.SpinButton.new_with_range(0, 59, 5)
        self.hh.set_value(9)
        tb = Gtk.Box(spacing=4, valign=Gtk.Align.CENTER)
        tb.append(self.hh)
        tb.append(Gtk.Label(label=":"))
        tb.append(self.mm)
        self.time_row.add_suffix(tb)
        g.add(self.time_row)
        self.days_row = Adw.ActionRow(title="Days")
        db_ = Gtk.Box(spacing=2, valign=Gtk.Align.CENTER)
        self.day_btns = []
        for i, d in enumerate("MTWTFSS"):
            b = Gtk.ToggleButton(label=d, active=i < 5)
            b.add_css_class("flat")
            b.add_css_class("circular")
            db_.append(b)
            self.day_btns.append(b)
        self.days_row.add_suffix(db_)
        g.add(self.days_row)
        self.interval = Adw.SpinRow.new_with_range(5, 60 * 24 * 7, 5)
        self.interval.set_title("Every (minutes)")
        self.interval.set_value(120)
        g.add(self.interval)
        self.priority = Adw.ComboRow(title="Priority", model=Gtk.StringList.new(["Low", "Medium", "High", "Critical"]))
        self.priority.set_selected(1)
        g.add(self.priority)
        page.add(g)
        tv.set_content(page)
        self.set_child(tv)
        self._sync()

    def _sync(self):
        k = self.KINDS[self.kind.get_selected()][0]
        self.at_row.set_visible(k == "once")
        self.time_row.set_visible(k in ("daily", "weekly"))
        self.days_row.set_visible(k == "weekly")
        self.interval.set_visible(k == "interval")

    def _save(self):
        k = self.KINDS[self.kind.get_selected()][0]
        title = self.title.get_text().strip()
        proj = self.projects[self.project.get_selected()]
        if not title:
            title = f"Work on {proj[1]}" if proj else ""
        try:
            self.win.store.add_reminder(
                title, k, message=self.message.get_text().strip(), project_id=proj[0] if proj else None,
                at=self.at.value if k == "once" else None,
                time_of_day=f"{int(self.hh.get_value()):02d}:{int(self.mm.get_value()):02d}" if k in ("daily", "weekly") else None,
                days=[i for i, b in enumerate(self.day_btns) if b.get_active()] if k == "weekly" else None,
                interval_minutes=int(self.interval.get_value()) if k == "interval" else None,
                priority=self.priority.get_selected() + 1)
        except ValueError as e:
            toast(self.win, str(e))
            return
        self.win.changed()
        toast(self.win, "Reminder scheduled ⏰")
        self.close()
        if self.on_done:
            self.on_done()


# ---------------------------------------------------------------------------
class DashboardWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="KushumPulse", default_width=1080, default_height=760)
        self.set_size_request(380, 480)
        self.store = app.store
        self.backend = app.backend
        from .. import config
        self.cfg = config.load()
        self.pages = {}
        self._changed_id = 0

        self.toast_overlay = Adw.ToastOverlay()
        self.split = Adw.NavigationSplitView(min_sidebar_width=210, max_sidebar_width=260)
        self.toast_overlay.set_child(self.split)
        self.set_content(self.toast_overlay)

        # sidebar
        side_tv = Adw.ToolbarView()
        side_hb = Adw.HeaderBar()
        tb = Gtk.Box(spacing=8)
        tb.append(avatar_widget(26))
        tb.append(label("KushumPulse", "heading"))
        side_hb.set_title_widget(tb)
        menu = Gio.Menu()
        menu.append("Quick capture", "app.quick-capture")
        menu.append("Show / hide the cat", "app.toggle-cat")
        menu.append("Keyboard shortcuts", "app.shortcuts")
        menu.append("About KushumPulse", "app.about")
        side_hb.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Menu"))
        side_tv.add_top_bar(side_hb)
        self.sidebar = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.sidebar.add_css_class("navigation-sidebar")
        self.side_rows = {}
        for key, title, icon in SECTIONS:
            row = Gtk.ListBoxRow()
            box = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6, margin_start=6)
            box.append(Gtk.Image(icon_name=icon))
            box.append(label(title))
            row.set_child(box)
            row.key = key
            self.side_rows[key] = row
            self.sidebar.append(row)
        self.sidebar.connect("row-activated", lambda lb, row: self.show_section(row.key))
        side_tv.set_content(Gtk.ScrolledWindow(child=self.sidebar, vexpand=True))
        self.split.set_sidebar(Adw.NavigationPage(title="KushumPulse", child=side_tv))

        self.nav = Adw.NavigationView()
        self.nav.add_css_class("kushum-content")
        self.split.set_content(Adw.NavigationPage(title="KushumPulse", child=self.nav))
        self.add_css_class("kushum-dashboard")

        bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 640sp"))
        bp.add_setter(self.split, "collapsed", True)
        self.add_breakpoint(bp)

        sc = Gtk.ShortcutController(scope=Gtk.ShortcutScope.GLOBAL)
        for trig, fn in (("<Control>n", lambda: self.open_new_project()),
                         ("<Control>f", lambda: self._focus_search()),
                         ("<Control>i", lambda: self.show_section("ideas", focus=True)),
                         ("<Control>r", lambda: self.open_reminder_dialog()),
                         ("<Control>comma", lambda: self.show_section("settings"))):
            sc.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string(trig),
                                              Gtk.CallbackAction.new(lambda *_a, f=fn: (f(), True)[1])))
        self.add_controller(sc)

        self.backend.on_state_changed(lambda: self.changed(notify=False, delay=400))
        self.connect("close-request", self._on_close)

    def _on_close(self, *_):
        self.backend.close()
        return False

    # -- navigation -------------------------------------------------------
    def section(self, key):
        if key not in self.pages:
            if key == "settings":
                from .settings_page import SettingsPage
                page = SettingsPage(self)
            elif key == "import":
                from .import_page import ImportPage
                page = ImportPage(self)
            else:
                page = {"today": TodayPage, "projects": ProjectsPage, "chats": ChatsPage, "tasks": TasksPage,
                        "reminders": RemindersPage,
                        "ideas": IdeasPage, "history": HistoryPage}[key](self)
            self.pages[key] = page
        return self.pages[key]

    def show_section(self, key, focus=False):
        page = self.section(key)
        try:
            page.refresh()
        except Exception:  # noqa: BLE001 - never let a broken page kill the window
            L.exception("refresh %s failed", key)
        self.nav.replace([page])
        self.current = key
        row = self.side_rows.get(key)
        if row and self.sidebar.get_selected_row() is not row:
            self.sidebar.select_row(row)
        self.split.set_show_content(True)
        if focus and hasattr(page, "focus"):
            page.focus()

    def _focus_search(self):
        self.show_section("projects")
        self.pages["projects"].search.grab_focus()

    def open_project(self, pid):
        from .project_page import ProjectPage
        self.nav.push(ProjectPage(self, pid))
        self.split.set_show_content(True)

    def open_new_project(self, draft=None):
        from .project_page import ProjectPage
        self.nav.push(ProjectPage(self, None, draft))
        self.split.set_show_content(True)

    def replace_with_project(self, old, pid):
        from .project_page import ProjectPage
        stack = self.nav.get_navigation_stack()
        pages = [stack.get_item(i) for i in range(stack.get_n_items())]
        new = ProjectPage(self, pid)
        pages = [new if p is old else p for p in pages]
        if new not in pages:
            pages.append(new)
        self.nav.replace(pages)

    def pop_to_list(self):
        if self.nav.find_page("projects"):
            self.nav.pop_to_tag("projects")
        else:
            self.show_section("projects")

    def open_reminder_dialog(self, project_id=None, on_done=None):
        ReminderDialog(self, project_id, on_done).present(self)

    # -- data -------------------------------------------------------------
    def changed(self, notify=True, delay=60):
        """Data changed: refresh visible lists and (optionally) tell the daemon to reschedule."""
        if notify:
            self.backend.notify_changed()
        if self._changed_id:
            GLib.source_remove(self._changed_id)
        self._changed_id = GLib.timeout_add(delay, self._do_refresh)

    def _do_refresh(self):
        self._changed_id = 0
        from .. import config
        self.cfg = config.load()
        vis = self.nav.get_visible_page()
        for page in self.pages.values():
            if page is vis or page.get_parent() is not None:
                try:
                    page.refresh()
                except Exception:  # noqa: BLE001
                    L.exception("refresh failed")
        return False

    def act(self, name, **args):
        r = self.backend.action(name, **args)
        if not r.get("ok"):
            toast(self, f"KushumPulse isn't running ({r.get('error', '')[:60]}). Start it from the app menu.")
        self.changed(notify=False)
        return r

    def start_project(self, pid, notification_id=None):
        r = self.backend.action("start_project", id=pid, **({"notification_id": notification_id} if notification_id else {}))
        if not r.get("ok"):
            self.store.update_project(pid, status="in_progress")
            self.store.start_session(pid)
            self.store.touch_activity(pid, "started", "work session")
            self.backend.notify_changed()
        toast(self, r.get("warning") or "Work session started. Go get it 🐾")
        self.changed(notify=False)

    def stop_session(self):
        r = self.backend.action("stop_session")
        if not r.get("ok"):
            self.store.stop_session()
            self.backend.notify_changed()
        toast(self, "Session stopped. Nice work")
        self.changed(notify=False)

    def task_row(self, tk, show_project=True):
        row = Adw.ActionRow(title=esc(tk["title"]))
        bits = []
        if show_project:
            bits.append(tk["project_name"])
        if tk["done"]:
            bits.append(f"done {ago(tk['completed_at'])}")
        elif tk["due_at"]:
            bits.append(f"due {until(tk['due_at'])}")
        row.set_subtitle(esc(" · ".join(b for b in bits if b)))
        chk = Gtk.CheckButton(active=bool(tk["done"]), valign=Gtk.Align.CENTER)

        def toggled(b, tid=tk["id"]):
            r = self.backend.action("complete_task", id=tid, done=b.get_active())
            if not r.get("ok"):
                self.store.set_task_done(tid, b.get_active())
                self.backend.notify_changed()
            self.changed(notify=False, delay=500)
        chk.connect("toggled", toggled)
        row.add_prefix(chk)
        row.set_activatable(True)
        row.connect("activated", lambda *_: self.open_project(tk["project_id"]))
        row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        return row


# ---------------------------------------------------------------------------
class QuickCapture(Adw.ApplicationWindow):
    """A tiny window: type an idea, Enter to save. Ctrl+Enter makes it a project."""

    def __init__(self, app):
        super().__init__(application=app, title="Quick capture", default_width=520, resizable=False)
        self.app = app
        self.toast_overlay = Adw.ToastOverlay()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=16, margin_bottom=16,
                      margin_start=16, margin_end=16)
        top = Gtk.Box(spacing=12)
        top.append(avatar_widget(44))
        top.append(label("What's the idea?", "title-3"))
        box.append(top)
        self.entry = Gtk.Entry(placeholder_text="Type it before it escapes…", hexpand=True)
        self.entry.connect("activate", lambda *_: self.save(False))
        box.append(self.entry)
        self.projects = [None, *[(p["id"], p["name"]) for p in app.store.list_projects(statuses=db.ACTIVE_STATUSES,
                                                                                       sort="activity")]]
        self.project = Gtk.DropDown.new_from_strings(["Loose idea (no project)", *[p[1] for p in self.projects[1:]]])
        row = Gtk.Box(spacing=8)
        row.append(label("Attach to", "dim-label"))
        self.project.set_hexpand(True)
        row.append(self.project)
        box.append(row)
        btns = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        b1 = Gtk.Button(label="New project from it")
        b1.set_tooltip_text("Ctrl+Enter")
        b1.connect("clicked", lambda *_: self.save(True))
        b2 = Gtk.Button(label="Save idea")
        b2.add_css_class("suggested-action")
        b2.connect("clicked", lambda *_: self.save(False))
        btns.append(b1)
        btns.append(b2)
        box.append(btns)
        self.toast_overlay.set_child(box)
        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar()
        hb.add_css_class("flat")
        tv.add_top_bar(hb)
        tv.set_content(self.toast_overlay)
        self.set_content(tv)
        sc = Gtk.ShortcutController()
        sc.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("Escape"),
                                         Gtk.CallbackAction.new(lambda *_: (self.close(), True)[1])))
        sc.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("<Control>Return"),
                                         Gtk.CallbackAction.new(lambda *_: (self.save(True), True)[1])))
        self.add_controller(sc)

    def save(self, as_project):
        text = self.entry.get_text().strip()
        if not text:
            return
        be, st = self.app.backend, self.app.store
        if as_project:
            first, _, rest = text.partition(". ")
            name = first[:80]
            r = be.action("add_project", name=name, description=text, status="idea", source_platform="manual")
            if not r.get("ok"):
                st.create_project(name, description=text, status="idea", source_platform="manual")
        else:
            proj = self.projects[self.project.get_selected()]
            args = {"text": text, "source": "quick-capture"}
            if proj:
                args["project_id"] = proj[0]
            r = be.action("capture_idea", **args)
            if not r.get("ok"):
                st.add_idea(text, proj[0] if proj else None, "quick-capture")
        self.close()


# ---------------------------------------------------------------------------
class DashboardApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.store = None
        self.backend = None
        self.window = None
        self.add_main_option("page", 0, GLib.OptionFlags.NONE, GLib.OptionArg.STRING, "Page to open", "PAGE")
        self.add_main_option("project", 0, GLib.OptionFlags.NONE, GLib.OptionArg.INT, "Project id", "ID")
        self.add_main_option("quick-capture", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, "Quick capture", None)

    def do_startup(self):
        Adw.Application.do_startup(self)
        log.setup()
        paths.ensure_dirs()
        self.store = db.Store()
        self.backend = BackendClient()
        # opening KushumPulse also (re)starts the backend via D-Bus activation, which
        # brings the cat back if it was quit earlier
        self.backend.bus.call(BUS_NAME, OBJECT_PATH, INTERFACE, "Ping", None, None, Gio.DBusCallFlags.NONE, 10000,
                              None, lambda c, r: _ignore(c, r))
        prov = Gtk.CssProvider()
        prov.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        icon_theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        icon_theme.add_search_path(str(paths.app_dir() / "assets" / "icons"))
        for name, fn in (("quick-capture", lambda: self.quick_capture()),
                         ("toggle-cat", self._toggle_cat),
                         ("about", self._about),
                         ("shortcuts", self._shortcuts)):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", lambda *_a, f=fn: f())
            self.add_action(a)
        self.set_accels_for_action("window.close", ["<Control>w"])
        self.set_accels_for_action("app.quit", ["<Control>q"])
        q = Gio.SimpleAction.new("quit", None)
        q.connect("activate", lambda *_: self.quit())
        self.add_action(q)

    def do_command_line(self, cmd):
        opts = cmd.get_options_dict().end().unpack()
        if opts.get("quick-capture"):
            self.quick_capture()
            return 0
        self.dashboard()
        page = opts.get("page")
        pid = opts.get("project")
        win = self.window
        if pid:
            win.show_section("projects")
            win.open_project(int(pid))
        elif page == "new-project":
            win.show_section("projects")
            win.open_new_project()
        elif page == "new-reminder":
            win.show_section("reminders")
            win.open_reminder_dialog()
        elif page in dict((s[0], 1) for s in SECTIONS):
            win.show_section(page, focus=page == "ideas")
        elif page == "project":
            win.show_section("projects")
        return 0

    def dashboard(self):
        if self.window is None:
            self.window = DashboardWindow(self)
            self.window.connect("destroy", lambda *_: setattr(self, "window", None))
            self.window.show_section("today")
        self.window.present()

    def quick_capture(self):
        w = QuickCapture(self)
        w.present()
        w.entry.grab_focus()

    def _toggle_cat(self):
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            bus.call_sync("io.github.kushum.Companion", "/io/github/kushum/Companion", "io.github.kushum.Companion1",
                          "ToggleHidden", None, None, Gio.DBusCallFlags.NO_AUTO_START, 2000, None)
        except GLib.Error as e:
            if self.window:
                toast(self.window, "The cat lives in GNOME Shell; log out and in once after installing. "
                      f"({e.message[:60]})", 6)

    def _about(self):
        a = Adw.AboutDialog(application_name="KushumPulse", application_icon="kushum",
                            version=__version__, developer_name="Kushum & you",
                            comments="A little cat that lives on your desktop and keeps your projects alive.\n"
                                     "Local-first: your projects never leave this computer.",
                            license_type=Gtk.License.MIT_X11)
        a.present(self.window)

    def _shortcuts(self):
        text = ("<b>Anywhere</b>\nSuper+Shift+K: open or close the cat's panel\nSuper+Shift+I: quick capture\n"
                "Super+Alt+K: hide or show the cat\n\n<b>Dashboard</b>\nCtrl+N: new project\nCtrl+F: search projects\n"
                "Ctrl+I: capture idea\nCtrl+R: new reminder\nCtrl+S: save project\nCtrl+,: settings\nCtrl+W: close")
        d = Adw.AlertDialog(heading="Keyboard shortcuts")
        d.set_body_use_markup(True)
        d.set_body(text)
        d.add_response("ok", "OK")
        d.present(self.window)


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    app = DashboardApp()
    return app.run([sys.argv[0] if sys.argv else "kushum-dashboard", *argv])


if __name__ == "__main__":
    sys.exit(main())
