"""Project editor (also used for new projects and imported drafts)."""
import os

from gi.repository import Adw, Gio, GLib, Gtk

from .. import db
from ..textutil import clean_list
from .common import (DateTimeButton, ago, confirm, esc, fmt_dt, label, text_view, toast, tv_text, until)

STATUS_KEYS = list(db.STATUSES)
PLATFORM_KEYS = ["manual", "chatgpt", "claude", "gemini", "file", "other"]
PLATFORM_LABELS = ["Manual", "ChatGPT", "Claude", "Gemini", "Imported file", "Other"]
RESEARCH_FIELDS = [
    ("objectives", "Objectives"), ("research_questions", "Research questions"), ("methodology", "Methodology"),
    ("tech_requirements", "Technical requirements"), ("progress", "Current progress"),
    ("open_questions", "Unresolved questions"),
]


def _list_text(v):
    if isinstance(v, list):
        return "\n".join(f"- {x}" for x in v)
    return v or ""


class ProjectPage(Adw.NavigationPage):
    def __init__(self, win, pid=None, draft=None):
        super().__init__(title="New project" if pid is None else "Project")
        if pid is not None:
            _p = win.store.get_project(pid, with_tasks=False)
            if _p:
                self.set_title(_p["name"])
        self.win = win
        self.store = win.store
        self.pid = pid
        self.draft = draft or {}
        self.p = self.store.get_project(pid) if pid else None
        if pid and not self.p:
            self.set_child(Adw.StatusPage(title="Project not found", icon_name="dialog-question-symbolic"))
            return
        self._build()

    # ------------------------------------------------------------------
    def _build(self):
        p = self.p or {}
        d = self.draft
        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar()
        self.save_btn = Gtk.Button(label="Save" if self.p else "Create project")
        self.save_btn.add_css_class("suggested-action")
        self.save_btn.connect("clicked", lambda *_: self.save())
        hb.pack_end(self.save_btn)
        if self.p:
            menu = Gio.Menu()
            menu.append("Open project folder", "proj.open-dir")
            menu.append("Open conversation", "proj.open-url")
            menu.append("Mark completed", "proj.complete")
            menu.append("Unarchive" if p["status"] == "archived" else "Archive", "proj.archive")
            if p["status"] == "archived":
                menu.append("Delete permanently…", "proj.delete")
            mb = Gtk.MenuButton(icon_name="view-more-symbolic", menu_model=menu, tooltip_text="More")
            hb.pack_end(mb)
            start = Gtk.Button(label="Start working", icon_name="media-playback-start-symbolic")
            start.set_child(Adw.ButtonContent(icon_name="media-playback-start-symbolic", label="Start working"))
            start.connect("clicked", lambda *_: self._start())
            hb.pack_start(start)
            ag = Gio.SimpleActionGroup()
            for name, fn in (("open-dir", self._open_dir), ("open-url", self._open_url), ("complete", self._complete),
                             ("archive", self._archive), ("delete", self._delete)):
                a = Gio.SimpleAction.new(name, None)
                a.connect("activate", lambda *_a, f=fn: f())
                ag.add_action(a)
            self.insert_action_group("proj", ag)
        tv.add_top_bar(hb)

        page = Adw.PreferencesPage()
        # --- basics
        g = Adw.PreferencesGroup(title="Project")
        if self.p:
            g.set_description(f"Created {fmt_dt(p['created_at'])} · last activity {ago(p['last_activity_at'])}")
        self.name = Adw.EntryRow(title="Name", text=p.get("name") or d.get("name", ""))
        g.add(self.name)
        self.status = Adw.ComboRow(title="Status", model=Gtk.StringList.new([db.STATUS_LABELS[s] for s in STATUS_KEYS]))
        self.status.set_selected(STATUS_KEYS.index(p.get("status") or d.get("status") or "planned"))
        g.add(self.status)
        self.priority = Adw.ComboRow(title="Priority", model=Gtk.StringList.new([db.PRIORITY_LABELS[i] for i in range(1, 5)]))
        self.priority.set_selected((p.get("priority") or d.get("priority") or 2) - 1)
        g.add(self.priority)
        self.category = Adw.EntryRow(title="Category", text=p.get("category") or d.get("category") or "General")
        g.add(self.category)
        dl_row = Adw.ActionRow(title="Deadline")
        self.deadline = DateTimeButton(p.get("deadline") or d.get("deadline"), with_time=True, placeholder="None")
        dl_row.add_suffix(self.deadline)
        g.add(dl_row)
        self.directory = Adw.EntryRow(title="Project folder", text=p.get("directory") or d.get("directory", ""))
        pick = Gtk.Button(icon_name="folder-open-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Choose folder")
        pick.add_css_class("flat")
        pick.connect("clicked", lambda *_: self._pick_folder())
        self.directory.add_suffix(pick)
        g.add(self.directory)
        self.url = Adw.EntryRow(title="Conversation link", text=p.get("conversation_url") or d.get("conversation_url", ""))
        g.add(self.url)
        self.platform = Adw.ComboRow(title="Source", model=Gtk.StringList.new(PLATFORM_LABELS))
        sp = p.get("source_platform") or d.get("source_platform") or "manual"
        self.platform.set_selected(PLATFORM_KEYS.index(sp) if sp in PLATFORM_KEYS else len(PLATFORM_KEYS) - 1)
        g.add(self.platform)
        page.add(g)

        g = Adw.PreferencesGroup(title="Description")
        self.description = text_view(p.get("description") or d.get("description", ""), 80)
        g.add(self.description)
        page.add(g)

        # --- tasks
        self.tasks_group = Adw.PreferencesGroup(title="Tasks", description="The first open task is the next action.")
        self.next_action = Adw.EntryRow(title="Next action (used when there are no tasks)",
                                        text=p.get("next_action") or d.get("next_action", ""))
        self.tasks_group.add(self.next_action)
        self.task_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.task_list.add_css_class("boxed-list")
        self.tasks_group.add(self.task_list)
        self.new_task = Adw.EntryRow(title="Add a task…", show_apply_button=True)
        self.new_task.connect("apply", lambda *_: self._add_task())
        self.new_task.connect("entry-activated", lambda *_: self._add_task())
        self.tasks_group.add(self.new_task)
        page.add(self.tasks_group)
        self.pending_tasks = list(d.get("next_tasks") or [])
        self._render_tasks()

        # --- research fields
        g = Adw.PreferencesGroup(title="Plan &amp; research", description="One item per line.")
        self.research = {}
        for key, title in RESEARCH_FIELDS:
            exp = Adw.ExpanderRow(title=title)
            val = p.get(key) if self.p else _list_text(d.get(key))
            if val:
                exp.set_subtitle(f"{len([x for x in val.splitlines() if x.strip()])} items")
                exp.set_expanded(key in ("objectives", "progress") and bool(val))
            tvw = text_view(val or "", 90)
            tvw.set_margin_top(6)
            tvw.set_margin_bottom(6)
            tvw.set_margin_start(6)
            tvw.set_margin_end(6)
            exp.add_row(tvw)
            self.research[key] = tvw
            g.add(exp)
        page.add(g)

        g = Adw.PreferencesGroup(title="Personal notes")
        self.notes = text_view(p.get("notes") or d.get("notes", ""), 90)
        g.add(self.notes)
        page.add(g)

        if self.p:
            self._build_reminders(page)
            self._build_chats(page)
            self._build_captures(page)
            self._build_history(page)

        tv.set_content(page)
        self.set_child(tv)
        sc = Gtk.ShortcutController()
        sc.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("<Control>s"),
                                         Gtk.CallbackAction.new(lambda *_: (self.save(), True)[1])))
        self.add_controller(sc)

    def _build_reminders(self, page):
        g = Adw.PreferencesGroup(title="Reminders for this project")
        add = Gtk.Button(icon_name="list-add-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Add reminder")
        add.add_css_class("flat")
        add.connect("clicked", lambda *_: self.win.open_reminder_dialog(project_id=self.pid, on_done=self.refresh))
        g.set_header_suffix(add)
        rows = [r for r in self.store.list_reminders() if r["project_id"] == self.pid]
        if not rows:
            g.add(Adw.ActionRow(title="No custom reminders", subtitle="Inactivity and deadline reminders are automatic."))
        for r in rows:
            row = Adw.ActionRow(title=esc(r["title"]),
                                subtitle=f"{r['kind']} · next {until(r['next_fire_at'])}" if r["next_fire_at"] else r["kind"])
            g.add(row)
        page.add(g)

    def _build_chats(self, page):
        from ..chats import PLATFORM_LABEL, display_title
        convs = [c for c in self.store.list_conversations(statuses=("linked",), limit=1000) if c["project_id"] == self.pid]
        g = Adw.PreferencesGroup(title="Linked AI chats",
                                 description="Opening or continuing these in Firefox counts as working on this project.")
        if not convs:
            g.add(Adw.ActionRow(title="No linked chats",
                                subtitle="Link one from “AI chats”, or set the conversation link above."))
        for c in convs:
            row = Adw.ActionRow(title=esc(display_title(c)),
                                subtitle=esc(f"{PLATFORM_LABEL.get(c['platform'], 'AI')} · last opened {ago(c['last_visit'])}"
                                             + (f" · {c['message_count']} messages synced" if c["synced_at"] else "")))
            b = Gtk.Button(icon_name="web-browser-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Open in Firefox")
            b.add_css_class("flat")
            b.connect("clicked", lambda *_b, u=c["url"]: Gio.AppInfo.launch_default_for_uri(u, None))
            row.add_suffix(b)
            g.add(row)
        page.add(g)

    def _build_captures(self, page):
        caps = self.store.list_captures(self.pid)
        if not caps:
            return
        g = Adw.PreferencesGroup(title="Captured conversations")
        for c in caps:
            row = Adw.ActionRow(title=esc(c["title"] or "Conversation"),
                                subtitle=f"{c['platform'] or 'text'} · {fmt_dt(c['created_at'])} · {c['size'] // 1000} kB",
                                activatable=True)
            row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            row.connect("activated", lambda *_r, cid=c["id"]: self._show_capture(cid))
            g.add(row)
        page.add(g)

    def _build_history(self, page):
        g = Adw.PreferencesGroup(title="History")
        acts = self.store.list_activity(self.pid, limit=25)
        for a in acts:
            g.add(Adw.ActionRow(title=esc(f"{a['kind'].replace('_', ' ').capitalize()}{': ' + a['detail'] if a['detail'] else ''}"),
                                subtitle=fmt_dt(a["at"])))
        page.add(g)

    # ------------------------------------------------------------------
    def _render_tasks(self):
        lb = self.task_list
        while (child := lb.get_first_child()) is not None:
            lb.remove(child)
        tasks = self.store.list_tasks(self.pid, pending_only=False) if self.pid else []
        if self.pid is None:
            for i, t in enumerate(self.pending_tasks):
                row = Adw.ActionRow(title=esc(t))
                rm = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER)
                rm.add_css_class("flat")
                rm.connect("clicked", lambda *_b, idx=i: (self.pending_tasks.pop(idx), self._render_tasks()))
                row.add_suffix(rm)
                lb.append(row)
        for t in tasks:
            row = Adw.ActionRow(title=esc(t["title"]))
            if t["done"]:
                row.add_css_class("dim-label")
                row.set_subtitle(f"Done {ago(t['completed_at'])}")
            elif t["due_at"]:
                row.set_subtitle(f"Due {until(t['due_at'])}")
            chk = Gtk.CheckButton(active=bool(t["done"]), valign=Gtk.Align.CENTER)
            chk.connect("toggled", lambda b, tid=t["id"]: self._toggle_task(tid, b.get_active()))
            row.add_prefix(chk)
            due = DateTimeButton(t["due_at"], with_time=True, placeholder="Due…")
            due.add_css_class("flat")
            due.callbacks.append(lambda v, tid=t["id"]: (self.store.update_task(tid, due_at=v), self.win.changed(),
                                                         self._render_tasks()))
            row.add_suffix(due)
            rm = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Delete task")
            rm.add_css_class("flat")
            rm.connect("clicked", lambda *_b, tid=t["id"]: (self.store.delete_task(tid), self.win.changed(), self._render_tasks()))
            row.add_suffix(rm)
            lb.append(row)
        lb.set_visible(bool(tasks) or bool(self.pending_tasks))

    def _add_task(self):
        title = self.new_task.get_text().strip()
        if not title:
            return
        self.new_task.set_text("")
        if self.pid is None:
            self.pending_tasks.append(title)
        else:
            self.store.add_task(self.pid, title)
            self.win.changed()
        self._render_tasks()

    def _toggle_task(self, tid, done):
        r = self.win.backend.action("complete_task", id=tid, done=done)
        if not r.get("ok"):
            self.store.set_task_done(tid, done)
        self.win.changed(notify=r.get("offline", False))
        GLib.timeout_add(250, lambda: (self._render_tasks(), False)[1])

    # ------------------------------------------------------------------
    def collect(self):
        fields = {
            "status": STATUS_KEYS[self.status.get_selected()],
            "priority": self.priority.get_selected() + 1,
            "category": self.category.get_text().strip() or "General",
            "deadline": self.deadline.value,
            "directory": self.directory.get_text().strip(),
            "conversation_url": self.url.get_text().strip(),
            "source_platform": PLATFORM_KEYS[self.platform.get_selected()] if self.platform.get_selected() < len(PLATFORM_KEYS) else "other",
            "description": tv_text(self.description),
            "next_action": self.next_action.get_text().strip(),
            "notes": tv_text(self.notes),
        }
        for key, _t in RESEARCH_FIELDS:
            raw = tv_text(self.research[key])
            fields[key] = "\n".join(f"- {x}" for x in clean_list(raw, 50, 1000))
        return self.name.get_text().strip(), fields

    def save(self):
        name, fields = self.collect()
        if not name:
            self.name.add_css_class("error")
            toast(self, "A project needs a name")
            return
        if fields["directory"]:
            fields["directory"] = os.path.expanduser(fields["directory"])
            if not os.path.isdir(fields["directory"]):
                toast(self, "Note: that folder doesn't exist yet")
        try:
            if self.pid is None:
                self.pid = self.store.create_project(name, **fields)
                if self.draft.get("_conversation_id"):
                    self.store.link_conversation(self.draft["_conversation_id"], self.pid)
                self.store.link_conversations_by_url(self.pid, fields["conversation_url"])
                for t in self.pending_tasks:
                    self.store.add_task(self.pid, t)
                self.pending_tasks = []
                raw = self.draft.get("_raw")
                if raw and raw.get("messages"):
                    from ..parse import transcript_text
                    self.store.add_capture(self.pid, raw.get("platform", ""), raw.get("url", ""), raw.get("title", ""),
                                           transcript_text(raw["messages"]))
                self.win.changed()
                self.win.backend.action("reload")
                toast(self, f"Created “{name}”")
                self.win.replace_with_project(self, self.pid)
                return
            old_status = self.p["status"]
            self.store.update_project(self.pid, name=name, **fields)
            self.store.link_conversations_by_url(self.pid, fields["conversation_url"])
            if fields["status"] == "completed" and old_status != "completed":
                self.win.backend.action("set_status", id=self.pid, status="completed")
            self.win.changed()
            self.p = self.store.get_project(self.pid)
            toast(self, "Saved")
        except ValueError as e:
            toast(self, str(e))

    def refresh(self):
        self.win.replace_with_project(self, self.pid)

    # ------------------------------------------------------------------
    def _pick_folder(self):
        dlg = Gtk.FileDialog(title="Choose project folder")
        cur = self.directory.get_text().strip()
        if cur and os.path.isdir(os.path.expanduser(cur)):
            dlg.set_initial_folder(Gio.File.new_for_path(os.path.expanduser(cur)))

        def done(d, res):
            try:
                f = d.select_folder_finish(res)
                if f:
                    self.directory.set_text(f.get_path())
            except GLib.Error:
                pass
        dlg.select_folder(self.win, None, done)

    def _start(self):
        self.save()
        r = self.win.backend.action("start_project", id=self.pid)
        if r.get("ok"):
            toast(self, r.get("warning") or "Work session started 🐾")
        else:
            toast(self, f"Couldn't reach KushumPulse: {r.get('error')}")
        self.win.changed(notify=False)

    def _open_dir(self):
        d = os.path.expanduser(self.directory.get_text().strip())
        if not d or not os.path.isdir(d):
            toast(self, "Set an existing project folder first")
            return
        r = self.win.backend.action("open_dir", id=self.pid)
        if not r.get("ok"):
            Gio.AppInfo.launch_default_for_uri(Gio.File.new_for_path(d).get_uri(), None)

    def _open_url(self):
        url = self.url.get_text().strip()
        if not url.startswith(("http://", "https://")):
            toast(self, "No conversation link")
            return
        Gio.AppInfo.launch_default_for_uri(url, None)

    def _complete(self):
        r = self.win.backend.action("complete_project", id=self.pid)
        if not r.get("ok"):
            self.store.update_project(self.pid, status="completed")
        self.win.changed(notify=False)
        toast(self, "Completed! 🎉")
        self.refresh()

    def _archive(self):
        new = "planned" if self.p["status"] == "archived" else "archived"
        self.store.update_project(self.pid, status=new)
        self.win.changed()
        toast(self, "Archived" if new == "archived" else "Restored")
        self.refresh()

    def _delete(self):
        def really():
            self.store.delete_project(self.pid)
            self.win.changed()
            self.win.pop_to_list()
        confirm(self.win, "Delete project permanently?",
                f"“{self.p['name']}”, its tasks and history will be removed. This cannot be undone "
                "(backups are kept in ~/.local/share/kushum/backups).", "Delete", True, really)

    def _show_capture(self, cid):
        c = self.store.get_capture(cid)
        if not c:
            return
        dlg = Adw.Dialog(title=c["title"] or "Conversation", content_width=760, content_height=640)
        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar())
        sw = Gtk.ScrolledWindow(vexpand=True)
        view = Gtk.TextView(editable=False, wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=12, bottom_margin=12,
                            left_margin=16, right_margin=16)
        view.get_buffer().set_text(c["raw_text"])
        sw.set_child(view)
        tv.set_content(sw)
        dlg.set_child(tv)
        dlg.present(self.win)
