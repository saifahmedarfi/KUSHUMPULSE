"""Settings: every option in settings.json, plus photo, backups and autostart."""
import os
import subprocess
import sys

from gi.repository import Adw, Gio, GLib, Gtk

from .. import config, paths
from .common import confirm, fmt_dt, toast

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
SERVICE = "kushum-pulse.service"


def _hm_row(title, value, cb, subtitle=None):
    row = Adw.ActionRow(title=title, subtitle=subtitle or "")
    h, m = (int(x) for x in value.split(":"))
    hs = Gtk.SpinButton.new_with_range(0, 23, 1)
    ms = Gtk.SpinButton.new_with_range(0, 59, 5)
    for s, v in ((hs, h), (ms, m)):
        s.set_value(v)
        s.set_valign(Gtk.Align.CENTER)
        s.set_orientation(Gtk.Orientation.HORIZONTAL)
        s.set_width_chars(2)
    box = Gtk.Box(spacing=4, valign=Gtk.Align.CENTER)
    box.append(hs)
    box.append(Gtk.Label(label=":"))
    box.append(ms)
    row.add_suffix(box)

    def changed(*_):
        cb(f"{int(hs.get_value()):02d}:{int(ms.get_value()):02d}")
    hs.connect("value-changed", changed)
    ms.connect("value-changed", changed)
    return row


class SettingsPage(Adw.NavigationPage):
    def __init__(self, win):
        super().__init__(title="Settings", tag="settings")
        self.win = win
        self._save_id = 0
        self.cfg = config.load()
        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar())
        self.page = Adw.PreferencesPage()
        tv.set_content(self.page)
        self.set_child(tv)
        self._build()

    def refresh(self):
        pass

    # -- helpers ----------------------------------------------------------
    def set(self, path, value):
        node = self.cfg
        keys = path.split(".")
        for k in keys[:-1]:
            node = node[k]
        if node.get(keys[-1]) == value:
            return
        node[keys[-1]] = value
        if self._save_id:
            GLib.source_remove(self._save_id)
        self._save_id = GLib.timeout_add(400, self._save)

    def _save(self):
        self._save_id = 0
        self.cfg = config.validate(self.cfg)
        config.save(self.cfg)
        # the daemon also watches the file; this makes it immediate
        self.win.backend.action("reload")
        return False

    def get(self, path):
        node = self.cfg
        for k in path.split("."):
            node = node[k]
        return node

    def switch(self, group, title, path, subtitle=None):
        row = Adw.SwitchRow(title=title, subtitle=subtitle or "", active=bool(self.get(path)))
        row.connect("notify::active", lambda r, *_: self.set(path, r.get_active()))
        group.add(row)
        return row

    def spin(self, group, title, path, lo, hi, step=1, subtitle=None, digits=0):
        row = Adw.SpinRow.new_with_range(lo, hi, step)
        row.set_title(title)
        if subtitle:
            row.set_subtitle(subtitle)
        row.set_digits(digits)
        row.set_value(self.get(path))
        cast = float if digits else int
        row.connect("notify::value", lambda r, *_: self.set(path, cast(r.get_value())))
        group.add(row)
        return row

    def combo(self, group, title, path, keys, labels, subtitle=None):
        row = Adw.ComboRow(title=title, subtitle=subtitle or "", model=Gtk.StringList.new(labels))
        cur = self.get(path)
        row.set_selected(keys.index(cur) if cur in keys else 0)
        row.connect("notify::selected", lambda r, *_: self.set(path, keys[r.get_selected()]))
        group.add(row)
        return row

    # -- build ------------------------------------------------------------
    def _build(self):
        p = self.page

        g = Adw.PreferencesGroup(title="Companion")
        self.combo(g, "Personality", "personality", ["gentle", "strict", "chaotic"],
                   ["Gentle cat: calm, nudges as often as your settings say",
                    "Strict cat: direct, twice as frequent, repeats ignored reminders",
                    "Chaotic cat: sarcastic, very frequent, random check-ins"])
        name = Adw.EntryRow(title="Cat's name", text=self.cfg["companion_name"])
        name.connect("changed", lambda e: self.set("companion_name", e.get_text().strip() or "Kushum"))
        g.add(name)
        you = Adw.EntryRow(title="Your name (optional, used in greetings)", text=self.cfg["user_name"])
        you.connect("changed", lambda e: self.set("user_name", e.get_text().strip()))
        g.add(you)
        p.add(g)

        g = Adw.PreferencesGroup(title="Photo", description="The cat's photo and its animation frames.")
        row = Adw.ActionRow(title="Change photo…",
                            subtitle="Frames are generated automatically; facial animation is tuned for the original photo")
        b = Gtk.Button(label="Choose…", valign=Gtk.Align.CENTER)
        b.connect("clicked", lambda *_: self._choose_photo())
        row.add_suffix(b)
        g.add(row)
        row = Adw.ActionRow(title="Restore the original photo")
        b = Gtk.Button(label="Reset", valign=Gtk.Align.CENTER)
        b.connect("clicked", lambda *_: self._run_cli(["reset-photo"], "Original photo restored"))
        row.add_suffix(b)
        g.add(row)
        p.add(g)

        g = Adw.PreferencesGroup(title="Appearance")
        self.combo(g, "Theme", "appearance.theme", ["auto", "dark", "light"], ["Follow system", "Dark glass", "Light glass"])
        self.spin(g, "Glass opacity", "appearance.opacity", 0.3, 1.0, 0.02, digits=2)
        self.spin(g, "Size", "appearance.scale", 0.75, 1.6, 0.05, digits=2)
        self.switch(g, "Background blur", "appearance.blur")
        self.combo(g, "Animations", "appearance.animations", ["full", "reduced", "off"], ["Full", "Reduced", "Off"])
        self.switch(g, "Stay visible over fullscreen apps", "appearance.show_over_fullscreen",
                    "Off: the cat hides while a video or game is fullscreen")
        self.switch(g, "Top-bar icon", "appearance.show_indicator")
        p.add(g)

        g = Adw.PreferencesGroup(title="Reminders")
        self.switch(g, "Reminders enabled", "reminders.enabled")
        self.switch(g, "Inactivity reminders", "reminders.inactivity_enabled")
        self.spin(g, "Gentle reminder after (hours)", "reminders.inactivity_gentle_hours", 1, 24 * 30)
        self.spin(g, "Stronger reminder after (hours)", "reminders.inactivity_strong_hours", 2, 24 * 60)
        self.spin(g, "“Where have you been?” after (days)", "reminders.absence_days", 1, 60)
        exp = Adw.ExpanderRow(title="Watch projects with status", subtitle="Inactivity is tracked for these")
        for key, lab in (("idea", "Idea"), ("planned", "Planned"), ("in_progress", "In progress"), ("paused", "Paused")):
            r = Adw.SwitchRow(title=lab, active=key in self.cfg["reminders"]["watch_statuses"])
            r.connect("notify::active", lambda rr, *_, k=key: self._toggle_watch(k, rr.get_active()))
            exp.add_row(r)
        g.add(exp)
        self.switch(g, "Detect activity from project folders", "reminders.auto_detect_activity",
                    "Editing files in a project's folder counts as working on it")
        self.combo(g, "Only nag about priority ≥", "reminders.min_priority", [1, 2, 3, 4],
                   ["Low (all projects)", "Medium", "High", "Critical"])
        self.switch(g, "Deadline warnings", "reminders.deadline_enabled")
        dl = Adw.EntryRow(title="Warn this many hours before deadlines (comma separated)",
                          text=", ".join(str(x) for x in self.cfg["reminders"]["deadline_warn_hours"]))
        dl.connect("changed", lambda e: self._set_warn(e.get_text()))
        g.add(dl)
        p.add(g)

        g = Adw.PreferencesGroup(title="Daily work session")
        self.switch(g, "Daily nudge", "reminders.daily_enabled")
        g.add(_hm_row("Time", self.cfg["reminders"]["daily_time"], lambda v: self.set("reminders.daily_time", v)))
        days = Gtk.Box(spacing=4, valign=Gtk.Align.CENTER)
        for i, d in enumerate(DAYS):
            t = Gtk.ToggleButton(label=d, active=i in self.cfg["reminders"]["daily_days"])
            t.add_css_class("flat")
            t.connect("toggled", lambda b, i=i: self._toggle_day(i, b.get_active()))
            days.append(t)
        row = Adw.ActionRow(title="Days")
        row.add_suffix(days)
        g.add(row)
        p.add(g)

        g = Adw.PreferencesGroup(title="Interruptions", description="Reminders over the limit are delayed, never lost.")
        self.spin(g, "Minimum minutes between reminders", "limits.min_gap_minutes", 1, 600)
        self.spin(g, "Maximum per hour", "limits.max_per_hour", 1, 30)
        self.spin(g, "Maximum per day", "limits.max_per_day", 1, 100)
        self.spin(g, "Default snooze (minutes)", "limits.default_snooze_minutes", 5, 1440, 5)
        self.spin(g, "Bubble stays for (seconds)", "limits.bubble_timeout_seconds", 10, 900, 5,
                  "After that, an unanswered reminder counts as ignored")
        self.switch(g, "Quiet hours", "quiet_hours.enabled")
        g.add(_hm_row("Quiet from", self.cfg["quiet_hours"]["start"], lambda v: self.set("quiet_hours.start", v)))
        g.add(_hm_row("Quiet until", self.cfg["quiet_hours"]["end"], lambda v: self.set("quiet_hours.end", v)))
        self.switch(g, "Sleepy cat at night", "night.enabled")
        g.add(_hm_row("Sleeps from", self.cfg["night"]["start"], lambda v: self.set("night.start", v)))
        g.add(_hm_row("Wakes at", self.cfg["night"]["end"], lambda v: self.set("night.end", v)))
        p.add(g)

        g = Adw.PreferencesGroup(title="Notifications")
        self.combo(g, "Delivery", "notifications.mode", ["auto", "bubble", "system", "both"],
                   ["Desktop notification + the cat's fire and \"!\"", "Cat only (fire and \"!\", no banner)",
                    "Desktop notifications only", "Both"])
        self.switch(g, "Urgent reminders also as desktop notification", "notifications.urgent_system_notification",
                    "Deadlines and overdue tasks")
        self.switch(g, "Notification sound", "notifications.sound")
        row = Adw.ActionRow(title="Send a test reminder")
        b = Gtk.Button(label="Test", valign=Gtk.Align.CENTER)
        b.connect("clicked", lambda *_: self._test())
        row.add_suffix(b)
        g.add(row)
        p.add(g)

        g = Adw.PreferencesGroup(title="AI chats (Firefox)",
                                 description="KushumPulse finds your ChatGPT, Claude and Gemini conversations in Firefox. "
                                             "Only those three sites are read, and nothing leaves this computer.")
        self.switch(g, "Find chats in Firefox history", "firefox.history_watch",
                    "Titles, links and when you opened them. No setup needed")
        self.switch(g, "Accept auto-sync from the Firefox extension", "capture.auto_sync",
                    "Full conversation text while you use the sites")
        self.switch(g, "Notify me about my AI chats", "reminders.chat_followup_enabled",
                    "A regular digest of new ChatGPT, Gemini and Claude chats, paced by the personality, "
                    "plus suggestions to turn promising ones into projects")
        self.spin(g, "Suggest after (hours)", "reminders.chat_followup_hours", 1, 24 * 14)
        row = Adw.ActionRow(title="Firefox extension", subtitle="Install KushumPulse in Firefox")
        b = Gtk.Button(label="Set up", valign=Gtk.Align.CENTER)
        b.connect("clicked", lambda *_: self.win.backend.action("open_capture_page"))
        row.add_suffix(b)
        g.add(row)
        p.add(g)

        g = Adw.PreferencesGroup(title="Starting work")
        self.combo(g, "Open project folder with", "work.open_command", ["auto", "code", "xdg-open"],
                   ["Automatic (VS Code if installed)", "VS Code", "File manager"])
        self.switch(g, "Also open the AI conversation", "work.open_conversation_on_start")
        p.add(g)

        g = Adw.PreferencesGroup(title="Local AI (optional)",
                                 description="Rephrase reminder lines with a local Ollama model. Nothing leaves this "
                                             "computer: only 127.0.0.1/localhost endpoints are accepted.")
        self.switch(g, "Use a local model", "llm.enabled")
        ep = Adw.EntryRow(title="Endpoint", text=self.cfg["llm"]["endpoint"])
        ep.connect("changed", lambda e: self.set("llm.endpoint", e.get_text().strip()))
        g.add(ep)
        mo = Adw.EntryRow(title="Model", text=self.cfg["llm"]["model"])
        mo.connect("changed", lambda e: self.set("llm.model", e.get_text().strip()))
        g.add(mo)
        p.add(g)

        g = Adw.PreferencesGroup(title="Data &amp; backups",
                                 description=f"Everything is stored locally in {paths.data_dir()}")
        self.switch(g, "Daily automatic backup", "backup.enabled")
        self.spin(g, "Backups to keep", "backup.keep", 2, 120)
        row = Adw.ActionRow(title="Back up now")
        b = Gtk.Button(label="Back up", valign=Gtk.Align.CENTER)
        b.connect("clicked", lambda *_: self._backup())
        row.add_suffix(b)
        g.add(row)
        self.restore_row = Adw.ExpanderRow(title="Restore a backup")
        g.add(self.restore_row)
        self._fill_backups()
        row = Adw.ActionRow(title="Open data folder")
        b = Gtk.Button(icon_name="folder-open-symbolic", valign=Gtk.Align.CENTER)
        b.add_css_class("flat")
        b.connect("clicked", lambda *_: Gio.AppInfo.launch_default_for_uri(
            Gio.File.new_for_path(str(paths.data_dir())).get_uri(), None))
        row.add_suffix(b)
        g.add(row)
        p.add(g)

        g = Adw.PreferencesGroup(title="Startup")
        self.autostart = Adw.SwitchRow(title="Start KushumPulse when I log in", active=self._autostart_enabled())
        self.autostart.connect("notify::active", lambda r, *_: self._set_autostart(r.get_active()))
        g.add(self.autostart)
        row = Adw.ActionRow(title="Quit KushumPulse for this session", subtitle="Reminders stop until you start it again")
        b = Gtk.Button(label="Quit", valign=Gtk.Align.CENTER)
        b.add_css_class("destructive-action")
        b.connect("clicked", lambda *_: confirm(self.win, "Quit KushumPulse?", "The cat and its reminders stop until you "
                                                "open KushumPulse again or log in next time.", "Quit", True,
                                                lambda: self.win.backend.action("quit")))
        row.add_suffix(b)
        g.add(row)
        p.add(g)

    # -- callbacks --------------------------------------------------------
    def _toggle_watch(self, key, on):
        cur = set(self.cfg["reminders"]["watch_statuses"])
        cur.add(key) if on else cur.discard(key)
        self.set("reminders.watch_statuses", sorted(cur))

    def _toggle_day(self, i, on):
        cur = set(self.cfg["reminders"]["daily_days"])
        cur.add(i) if on else cur.discard(i)
        self.set("reminders.daily_days", sorted(cur))

    def _set_warn(self, text):
        vals = []
        for part in text.replace(";", ",").split(","):
            try:
                v = int(float(part.strip()))
            except ValueError:
                continue
            if 0 < v <= 24 * 60:
                vals.append(v)
        if vals:
            self.set("reminders.deadline_warn_hours", sorted(set(vals), reverse=True))

    def _test(self):
        r = self.win.backend.action("test_reminder")
        toast(self, "Sent. Look at your cat 🐾" if r.get("ok") else f"KushumPulse isn't running: {r.get('error', '')[:80]}")

    def _backup(self):
        r = self.win.backend.action("backup")
        if not r.get("ok"):
            from .. import backup
            try:
                backup.make_backup(self.win.store, self.cfg["backup"]["keep"], "manual")
            except Exception as e:  # noqa: BLE001
                toast(self, f"Backup failed: {e}")
                return
        toast(self, "Backup saved")
        self._fill_backups()

    def _fill_backups(self):
        from .. import backup
        for r in getattr(self, "_backup_rows", []):
            self.restore_row.remove(r)
        self._backup_rows = []
        items = backup.list_backups()[:20]
        self.restore_row.set_subtitle(f"{len(items)} available" if items else "No backups yet")
        for path in items:
            row = Adw.ActionRow(title=path.name, subtitle=fmt_dt(int(path.stat().st_mtime)))
            b = Gtk.Button(label="Restore", valign=Gtk.Align.CENTER)
            b.connect("clicked", lambda *_b, pth=path: self._restore(pth))
            row.add_suffix(b)
            self.restore_row.add_row(row)
            self._backup_rows.append(row)

    def _restore(self, pth):
        def go():
            from .. import backup
            try:
                backup.restore(self.win.store, pth)
            except Exception as e:  # noqa: BLE001
                toast(self, f"Restore failed: {e}")
                return
            self.win.changed()
            toast(self, "Restored. A safety backup of the previous data was made first")
            self._fill_backups()
        confirm(self.win, "Restore this backup?", f"Your current projects will be replaced with {pth.name}. "
                "A safety backup of the current data is made first.", "Restore", True, go)

    def _choose_photo(self):
        dlg = Gtk.FileDialog(title="Choose a cat photo")
        f = Gtk.FileFilter()
        f.set_name("Images")
        f.add_mime_type("image/*")
        store = Gio.ListStore.new(Gtk.FileFilter)
        store.append(f)
        dlg.set_filters(store)

        def done(d, res):
            try:
                file = d.open_finish(res)
            except GLib.Error:
                return
            if file and file.get_path():
                self._run_cli(["set-photo", file.get_path()], "New photo applied")
        dlg.open(self.win, None, done)

    def _run_cli(self, args, ok_msg):
        argv = [sys.executable, "-m", "kushum.cli", *args]
        pp = os.environ.get("PYTHONPATH")
        launcher = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE)
        launcher.setenv("PYTHONPATH", str(paths.app_dir()) + (":" + pp if pp else ""), True)
        try:
            proc = launcher.spawnv(argv)
        except GLib.Error as e:
            toast(self, str(e.message))
            return

        def fin(p, res):
            try:
                _ok, out, _err = p.communicate_utf8_finish(res)
            except GLib.Error as e:
                toast(self, e.message)
                return
            if p.get_exit_status() == 0:
                toast(self, ok_msg)
            else:
                toast(self, (out or "Failed").strip().splitlines()[-1][:120])
        proc.communicate_utf8_async(None, None, fin)

    def _autostart_enabled(self):
        return not paths.autostart_disabled_flag().exists()

    def _set_autostart(self, on):
        # The flag file is read by the shell extension (it would otherwise start the
        # backend through D-Bus activation); systemd enablement is kept in sync.
        flag = paths.autostart_disabled_flag()
        try:
            if on:
                flag.unlink(missing_ok=True)
            else:
                flag.parent.mkdir(parents=True, exist_ok=True)
                flag.write_text("KushumPulse autostart disabled from settings\n")
            subprocess.run(["systemctl", "--user", "enable" if on else "disable", SERVICE],
                           capture_output=True, text=True, timeout=10)
            toast(self, "KushumPulse will start at login" if on else
                  "Autostart off. The cat still comes back if you open KushumPulse yourself")
        except (OSError, subprocess.SubprocessError) as e:
            toast(self, f"Couldn't change autostart: {e}")
