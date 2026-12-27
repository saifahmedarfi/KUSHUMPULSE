"""KushumPulse backend daemon.

* Owns io.github.kushum.Pulse on the session bus (single instance).
* Runs the reminder engine on precise GLib timers (no polling).
* Serves state to the GNOME Shell companion and receives its actions.
* Hosts the local capture endpoint for the browser extensions.
"""
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time

import gi
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

from . import (APP_NAME, BUS_NAME, COMPANION_BUS_NAME, EXTENSION_UUID, INTERFACE, OBJECT_PATH, __version__,  # noqa: E402
               backup, chats, config, db, firefox, llm, log, parse, paths, personality)
from .notifier import Notifier  # noqa: E402
from .scheduler import Engine  # noqa: E402


def digest_conv_id(key):
    """Conversation named by a chat_digest notification key (chatdigest:<mark>:<conversation>)."""
    return int(key.rsplit(":", 1)[1])


def chats_id_from(cand):
    """Conversation id of a chat_followup candidate (also works for snoozed re-fires)."""
    if cand.get("conversation_id"):
        return int(cand["conversation_id"])
    try:
        return int(str(cand.get("key", "")).split(":")[1])
    except (IndexError, ValueError):
        return 0
from .schedule_util import in_window, next_boundary, humanize_ago, humanize_delta, humanize_until  # noqa: E402

L = log.get("service")

IFACE_XML = f"""
<node>
  <interface name="{INTERFACE}">
    <method name="GetState"><arg type="s" name="state" direction="out"/></method>
    <method name="GetPanel"><arg type="s" name="panel" direction="out"/></method>
    <method name="Action">
      <arg type="s" name="name" direction="in"/>
      <arg type="s" name="args" direction="in"/>
      <arg type="s" name="result" direction="out"/>
    </method>
    <method name="Ping"><arg type="s" name="version" direction="out"/></method>
    <signal name="StateChanged"><arg type="s" name="state"/></signal>
    <signal name="Event"><arg type="s" name="event"/></signal>
    <signal name="Quitting"/>
  </interface>
</node>
"""

URGENT = ("overdue", "task_overdue", "deadline_soon")


def quit_flag_path():
    rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(rt, "kushum-quit")


class Service:
    def __init__(self):
        paths.ensure_dirs()
        self.cfg = config.load()
        self.store = db.Store()
        if not self.store.integrity_ok():
            L.error("database integrity check failed - see `kushum doctor` and backups in %s", paths.backups_dir())
        self.engine = Engine(self.store, lambda: self.cfg)
        self.loop = GLib.MainLoop()
        self.conn = None
        self.reg_id = 0
        self.timer = 0
        self.state_timer = 0
        self.companion_present = False
        self.notifier = None
        self.web = None
        self._greeting_cache = {}
        self._last_state_json = ""
        self._emit_pending = 0
        self._scan_id = 0
        self._last_scan = 0
        self._ff_monitors = []
        try:
            os.unlink(quit_flag_path())
        except OSError:
            pass

    # -- lifecycle --------------------------------------------------------
    def run(self):
        self.conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        node = Gio.DBusNodeInfo.new_for_xml(IFACE_XML)
        self.reg_id = self.conn.register_object(OBJECT_PATH, node.interfaces[0], self._on_call, None, None)
        self.owner_id = Gio.bus_own_name_on_connection(self.conn, BUS_NAME, Gio.BusNameOwnerFlags.DO_NOT_QUEUE,
                                                       self._on_name_acquired, self._on_name_lost)
        self.watch_id = Gio.bus_watch_name_on_connection(self.conn, COMPANION_BUS_NAME, Gio.BusNameWatcherFlags.NONE,
                                                         self._on_companion_appeared, self._on_companion_vanished)
        self.notifier = Notifier(self.conn, self._on_system_action)
        # logind lives on the system bus: re-evaluate after resume from suspend
        try:
            sysbus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
            sysbus.signal_subscribe("org.freedesktop.login1", "org.freedesktop.login1.Manager", "PrepareForSleep",
                                    "/org/freedesktop/login1", None, Gio.DBusSignalFlags.NONE, self._on_sleep, None)
            self._sysbus = sysbus
        except GLib.Error:
            self._sysbus = None
        self._watch_config()
        self._start_web()
        try:
            gi.require_version("GLibUnix", "2.0")
            from gi.repository import GLibUnix
            add_signal = GLibUnix.signal_add
        except (ImportError, ValueError, AttributeError):
            add_signal = GLib.unix_signal_add
        for sig in (signal.SIGTERM, signal.SIGINT):
            add_signal(GLib.PRIORITY_DEFAULT, sig, self._on_signal)
        GLib.timeout_add_seconds(30, self._daily_maintenance)
        GLib.timeout_add_seconds(150, self._check_companion_health)
        self._start_history_watch()
        self.reschedule()
        self._schedule_state_refresh()
        L.info("KushumPulse backend %s started (db=%s)", __version__, self.store.path)
        self.loop.run()
        self._shutdown()

    def _on_name_acquired(self, conn, name):
        L.info("owns %s", name)

    def _on_name_lost(self, conn, name):
        L.warning("could not own %s (already running?) - exiting", name)
        self.loop.quit()

    def _on_signal(self):
        L.info("signal received, stopping")
        self.loop.quit()
        return GLib.SOURCE_REMOVE

    def _shutdown(self):
        if self.web:
            self.web.stop()
        # work sessions deliberately survive backend restarts
        self.store.close()
        L.info("stopped")

    def _on_sleep(self, conn, sender, path, iface, sig, params, data):
        (going,) = params.unpack()
        if not going:
            L.info("resumed from suspend, re-evaluating")
            GLib.timeout_add_seconds(3, lambda: (self.reschedule(), self.emit_state(), False)[-1])
            self._queue_scan(20)

    def _watch_config(self):
        f = Gio.File.new_for_path(str(paths.config_path()))
        self._cfg_mon = f.monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
        self._cfg_mon.set_rate_limit(500)
        self._cfg_mon.connect("changed", self._on_config_changed)

    def _on_config_changed(self, *a):
        new = config.load()
        if new != self.cfg:
            L.info("settings changed")
            watch_changed = new["firefox"]["history_watch"] != self.cfg["firefox"]["history_watch"]
            self.cfg = new
            if watch_changed:
                self._start_history_watch()
            self.reschedule()
            self.emit_state()

    def _start_web(self):
        try:
            from .webserver import CaptureServer
            self.web = CaptureServer(self, self.cfg["capture"]["port"])
            self.web.start()
        except OSError as e:
            L.error("capture server could not start on port %s: %s", self.cfg["capture"]["port"], e)
            self.web = None

    def _daily_maintenance(self):
        backup.maybe_daily(self.store, self.cfg)
        # prune very old history (keep 180 days)
        cutoff = int(time.time()) - 180 * 86400
        self.store.conn.execute("DELETE FROM notifications WHERE shown_at < ? AND status != 'snoozed'", (cutoff,))
        GLib.timeout_add_seconds(6 * 3600, self._daily_maintenance)
        return GLib.SOURCE_REMOVE

    # -- AI chats: Firefox history watcher --------------------------------------
    def _start_history_watch(self):
        for m in self._ff_monitors:
            m.cancel()
        self._ff_monitors = []
        if not self.cfg["firefox"]["history_watch"]:
            return
        for prof in firefox.profiles():
            for name in ("places.sqlite-wal", "places.sqlite"):
                try:
                    mon = Gio.File.new_for_path(str(prof / name)).monitor_file(Gio.FileMonitorFlags.NONE, None)
                except GLib.Error:
                    continue
                mon.set_rate_limit(5000)
                mon.connect("changed", lambda *_a: self._queue_scan())
                self._ff_monitors.append(mon)
        L.info("watching Firefox history (%d files) for ChatGPT/Claude/Gemini chats", len(self._ff_monitors))
        self._queue_scan(15)

    def _queue_scan(self, delay=None):
        """Event driven: Firefox wrote its history -> scan, at most every few minutes."""
        if self._scan_id or not self.cfg["firefox"]["history_watch"]:
            return
        if delay is None:
            gap = int(self.cfg["firefox"]["min_scan_minutes"] * 60)
            delay = max(20, self._last_scan + gap - int(time.time()))
        self._scan_id = GLib.timeout_add_seconds(int(delay), self.scan_history)

    def scan_history(self):
        self._scan_id = 0
        self._last_scan = int(time.time())
        if not self.cfg["firefox"]["history_watch"]:
            return GLib.SOURCE_REMOVE
        t = self._last_scan
        inbox_cut = t - self.cfg["firefox"]["inbox_days"] * 86400
        changed = 0
        for prof in firefox.profiles():
            mk = f"ff_seen_us:{prof.name}"
            since = int(self.store.meta_get(mk, "0") or 0)
            rows = firefox.read_conversations(prof, since)
            if rows is None:
                continue
            newest = since
            for r in rows:
                newest = max(newest, r["last_us"])
                initial = "old" if since == 0 and r["last_visit"] < inbox_cut else "inbox"
                conv, created = self.store.upsert_conversation(
                    r["platform"], r["key"], r["url"], chats.clean_title(r["title"]), last_visit=r["last_visit"],
                    visit_days=r["visit_days"], first_seen=r["first_visit"], source="history", initial_status=initial)
                changed += 1
                if conv["status"] == "linked" and conv["project_id"]:
                    p = self.store.get_project(conv["project_id"], with_tasks=False)
                    if p and r["last_visit"] > p["last_activity_at"]:
                        label = chats.PLATFORM_LABEL.get(r["platform"], "AI")
                        self.store.touch_activity(p["id"], "chat", f"{label}: {conv['title']}", at=r["last_visit"])
            self.store.meta_set(mk, newest)
        if changed:
            L.info("Firefox history: %d AI conversation(s) new or updated", changed)
            self.data_changed()
        return GLib.SOURCE_REMOVE

    # -- AI chats: Firefox extension auto-sync (called from the web server thread) --
    def ingest_chat(self, payload):
        ident = chats.identify(payload.get("url", ""))
        if not ident:
            return {"ok": False, "error": "not a conversation page"}
        platform, key, url = ident
        msgs = payload.get("messages") or []
        if not msgs:
            return {"ok": True, "skipped": "empty"}
        chash = chats.content_hash(msgs)
        old = self.store.conversation_by_key(key)
        if old and old["content_hash"] == chash:
            return {"ok": True, "unchanged": True, "status": old["status"], "project_id": old["project_id"]}
        draft = parse.structure(msgs, payload.get("title", ""), url, platform)
        score = chats.project_score(draft)
        title = chats.clean_title(payload.get("title", "")) or draft["name"]
        t = int(time.time())
        conv, created = self.store.upsert_conversation(platform, key, url, title, last_visit=t, messages=msgs,
                                                       chash=chash, score=score, source="extension")
        pid = conv["project_id"] if conv["status"] == "linked" else None
        if pid and self.store.get_project(pid, with_tasks=False):
            self.store.touch_activity(pid, "chat", f"{chats.PLATFORM_LABEL.get(platform, 'AI')}: {title}")
            self.store.upsert_capture(pid, platform, url, title, parse.transcript_text(msgs))
        elif conv["status"] == "inbox" and score >= chats.PROJECT_SCORE_MIN and \
                (created or (old and old["project_score"] < chats.PROJECT_SCORE_MIN)):
            GLib.idle_add(self._chat_noticed, conv["id"])
        GLib.idle_add(self.data_changed)
        return {"ok": True, "status": conv["status"], "project_id": pid, "conversation_id": conv["id"],
                "looks_like_project": score >= chats.PROJECT_SCORE_MIN}

    def _chat_noticed(self, cid):
        """A chat just turned into a real plan: one gentle, actionable bubble (rate limited)."""
        t = int(time.time())
        if self.is_night(t) or self._quiet(t) or t - int(self.store.meta_get("last_chat_notice", "0") or 0) < 15 * 60:
            return False
        conv = self.store.get_conversation(cid)
        if not conv or conv["status"] != "inbox":
            return False
        self.store.meta_set("last_chat_notice", t)
        self.react("chat_detected", title=chats.display_title(conv), platform=chats.PLATFORM_LABEL.get(conv["platform"], "AI"),
                   buttons=[{"label": "Make it a project", "action": "chat_to_project", "primary": True,
                             "args": {"conversation_id": cid}},
                            {"label": "Not a project", "action": "chat_ignore", "args": {"conversation_id": cid}}],
                   timeout=25)
        return False

    def _quiet(self, t):
        q = self.cfg["quiet_hours"]
        return q["enabled"] and in_window(t, q["start"], q["end"])

    # -- companion presence -------------------------------------------------
    def _check_companion_health(self):
        """GNOME-update recovery: if the shell extension failed to load (error / out of
        date), say so once per GNOME version. Reminders keep working as desktop
        notifications in the meantime (notifications.mode 'auto')."""
        if self.companion_present:
            return GLib.SOURCE_REMOVE
        try:
            r = self.conn.call_sync("org.gnome.Shell.Extensions", "/org/gnome/Shell/Extensions",
                                    "org.gnome.Shell.Extensions", "GetExtensionInfo",
                                    GLib.Variant("(s)", (EXTENSION_UUID,)), GLib.VariantType("(a{sv})"),
                                    Gio.DBusCallFlags.NO_AUTO_START, 3000, None)
            info = r.unpack()[0]
            shell = self.conn.call_sync("org.gnome.Shell", "/org/gnome/Shell", "org.freedesktop.DBus.Properties",
                                        "Get", GLib.Variant("(ss)", ("org.gnome.Shell", "ShellVersion")),
                                        GLib.VariantType("(v)"), Gio.DBusCallFlags.NO_AUTO_START, 3000,
                                        None).unpack()[0]
        except GLib.Error as e:
            L.info("companion health check skipped: %s", e.message)
            return GLib.SOURCE_REMOVE
        state = int(info.get("state", 0) or 0)
        if state not in (3, 4):          # ERROR, OUT_OF_DATE
            return GLib.SOURCE_REMOVE
        key = f"ext_warned_{shell}_{state}"
        if self.store.meta_get(key):
            return GLib.SOURCE_REMOVE
        self.store.meta_set(key, int(time.time()))
        why = "isn't marked compatible with" if state == 4 else "failed to start on"
        L.warning("shell extension %s GNOME %s: %s", why, shell, info.get("error", ""))
        self.notifier.notify(0, "KushumPulse's desktop cat is offline",
                             f"The cat {why} GNOME {shell}. Your reminders still arrive as notifications. "
                             "Run “kushum doctor --fix” in a terminal, or reinstall KushumPulse.")
        return GLib.SOURCE_REMOVE

    def _on_companion_appeared(self, conn, name, owner):
        L.info("companion (shell extension) connected")
        self.companion_present = True

    def _on_companion_vanished(self, conn, name):
        if self.companion_present:
            L.info("companion disconnected")
        self.companion_present = False

    # -- scheduling ---------------------------------------------------------
    def reschedule(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        t = int(time.time())
        paused = int(self.store.meta_get("paused_until", "0") or 0)
        if paused > t:
            wake = paused
            chosen = None
        else:
            try:
                chosen, wake = self.engine.evaluate(t)
            except Exception:  # noqa: BLE001
                L.exception("reminder evaluation failed")
                chosen, wake = None, t + 300
        if chosen:
            self.fire(chosen, t)
        delay = max(1, wake - t)
        self.timer = GLib.timeout_add_seconds(delay, self._on_timer)
        L.debug("next reminder check in %ss", delay)

    def _on_timer(self):
        self.timer = 0
        self.reschedule()
        return GLib.SOURCE_REMOVE

    def _schedule_state_refresh(self):
        """Refresh the pill at greeting / night boundaries (no polling)."""
        if self.state_timer:
            GLib.source_remove(self.state_timer)
        t = int(time.time())
        times = ["05:00", "12:00", "18:00", "23:00"]
        if self.cfg["night"]["enabled"]:
            times += [self.cfg["night"]["start"], self.cfg["night"]["end"]]
        nb = next_boundary(t, times) or t + 3600
        self.state_timer = GLib.timeout_add_seconds(max(1, nb - t + 1), self._on_state_timer)

    def _on_state_timer(self):
        self.state_timer = 0
        self._greeting_cache.clear()
        if self.is_night():
            self.emit_event({"type": "reaction", "event": "late_night", "mood": "sleep",
                             "message": self.say("late_night")})
        self.emit_state()
        self._schedule_state_refresh()
        return GLib.SOURCE_REMOVE

    # -- messages -------------------------------------------------------------
    def say(self, event, **ctx):
        ctx.setdefault("name", self.cfg["user_name"])
        ctx.setdefault("cat", self.cfg["companion_name"])
        return personality.pick(self.cfg["personality"], event, **ctx)

    def is_night(self, t=None):
        n = self.cfg["night"]
        return n["enabled"] and in_window(t or time.time(), n["start"], n["end"])

    def _ctx_for(self, cand, t):
        ctx = {}
        p = self.store.get_project(cand["project_id"], with_tasks=False) if cand.get("project_id") else None
        if p:
            ctx["project"] = p["name"]
            nt = self.store.list_tasks(p["id"], pending_only=True, limit=1)
            ctx["task"] = (nt[0]["title"] if nt else p["next_action"]) or ""
        if cand.get("task_id"):
            task = self.store.get_task(cand["task_id"])
            if task:
                ctx["task"] = task["title"]
                ctx.setdefault("project", task["project_name"])
        if cand.get("idle"):
            ctx["days"] = humanize_delta(cand["idle"])
        if cand.get("due"):
            ctx["when"] = humanize_until(cand["due"], t).replace("overdue", "ago")
        if cand["event"] == "custom":
            title = cand.get("title") or ""
            msg = cand.get("message") or ""
            ctx["title"] = f"{title} - {msg}" if msg else title
        if cand["event"] == "chat_followup":
            conv = self.store.get_conversation(chats_id_from(cand))
            if conv:
                ctx["title"] = chats.display_title(conv)
                ctx["platform"] = chats.PLATFORM_LABEL.get(conv["platform"], "AI")
                ctx["when"] = humanize_ago(conv["first_seen"], t)
        if cand["event"] == "chat_digest":
            ids = cand.get("chat_ids")
            if ids:
                q = ",".join("?" * len(ids))
                rows = self.store.conn.execute(
                    f"SELECT platform, COUNT(*) FROM conversations WHERE id IN ({q}) GROUP BY platform "
                    "ORDER BY COUNT(*) DESC", ids).fetchall()
            else:                       # a repeat: summarise what is still waiting
                rows = self.store.conn.execute(
                    "SELECT platform, COUNT(*) FROM conversations WHERE status='inbox' AND last_visit >= ? "
                    "GROUP BY platform ORDER BY COUNT(*) DESC", (t - 14 * 86400,)).fetchall()
            n = sum(c for _p, c in rows)
            ctx["chats"] = f"{n} new AI chat" + ("" if n == 1 else "s")
            ctx["breakdown"] = ", ".join(f"{c} {chats.PLATFORM_LABEL.get(pf, pf)}" for pf, c in rows)
            conv = self.store.get_conversation(digest_conv_id(cand["key"]))
            if conv:
                ctx["title"] = chats.display_title(conv)
                ctx["platform"] = chats.PLATFORM_LABEL.get(conv["platform"], "AI")
        if cand["event"] in ("daily_session", "absent") and "project" not in ctx:
            top = self.top_project()
            ctx["project"] = top["name"] if top else "your projects"
            if top:
                ctx["task"] = top.get("first_task") or top.get("next_action") or ""
        return ctx, p

    def fire(self, cand, t):
        if cand.get("refire"):
            # rebuild context for a snoozed notification coming back
            r = self.store.get_reminder(cand["reminder_id"]) if cand.get("reminder_id") else None
            if r:
                cand.update(title=r["title"], message=r["message"])
            p = self.store.get_project(cand["project_id"], with_tasks=False) if cand.get("project_id") else None
            if cand["event"] in ("inactive_1", "inactive_2") and p:
                cand["idle"] = t - p["last_activity_at"]
            if cand["event"] in ("deadline_soon", "overdue") and p:
                cand["due"] = p["deadline"]
        if cand["event"] == "chat_followup":
            conv = self.store.get_conversation(chats_id_from(cand))
            if not conv or conv["status"] != "inbox":
                if cand.get("refire"):
                    n = self.store.notification_by_key(cand["key"])
                    if n:
                        self.store.set_notification_status(n["id"], "expired")
                return
            cand["conversation"] = {"id": conv["id"], "title": chats.display_title(conv), "platform": conv["platform"]}
        if cand["event"] == "chat_digest":
            conv = self.store.get_conversation(digest_conv_id(cand["key"]))
            if not conv or conv["status"] != "inbox":
                if cand.get("refire"):
                    n = self.store.notification_by_key(cand["key"])
                    if n:
                        self.store.set_notification_status(n["id"], "expired")
                return
            cand["conversation"] = {"id": conv["id"], "title": chats.display_title(conv), "platform": conv["platform"]}
            if cand.get("mark"):
                self.store.meta_set("chat_digest_mark", cand["mark"])
        ctx, project = self._ctx_for(cand, t)
        say_event = cand["event"]
        if say_event == "chat_followup":
            conv = self.store.get_conversation(chats_id_from(cand))
            if conv and (conv["project_score"] or 0) < chats.PROJECT_SCORE_MIN:
                say_event = "chat_return"          # known from history only: you keep reopening it
                ctx["visits"] = f"on {conv['visit_days']} different days"
        message = self.say(say_event, **ctx)
        nid = self.store.record_notification(cand["key"], cand["event"], message, self.cfg["personality"],
                                             level=cand.get("level", 1), project_id=cand.get("project_id"),
                                             reminder_id=cand.get("reminder_id"), task_id=cand.get("task_id"), at=t)
        if cand.get("reminder_id") and not cand.get("refire"):
            self.store.reminder_fired(cand["reminder_id"], t)
        L.info("reminder fired: %s (%s)", cand["event"], cand["key"])
        mood = personality.EVENT_MOOD.get(cand["event"], "notification")

        def deliver(text):
            if text != message:
                self.store.conn.execute("UPDATE notifications SET message=? WHERE id=?", (text, nid))
            self._deliver(nid, cand, text, mood, project)
            return False
        llm.rephrase_async(self.cfg, self.cfg["personality"], message, ctx.get("project"),
                           lambda txt: GLib.idle_add(deliver, txt))

    def _deliver(self, nid, cand, message, mood, project):
        urgent = cand["event"] in URGENT
        actions = ["start", "snooze", "dismiss"] if project else ["snooze", "dismiss"]
        conv = None
        if cand["event"] == "chat_followup":
            conv = cand.get("conversation") or {"id": chats_id_from(cand)}
            actions = ["make_project", "snooze", "dismiss"]
        elif cand["event"] == "chat_digest":
            conv = cand.get("conversation") or {"id": digest_conv_id(cand["key"])}
            actions = ["make_project", "snooze", "dismiss"]
        ev = {"type": "reminder", "id": nid, "event": cand["event"], "mood": mood, "message": message,
              "urgent": urgent, "actions": actions, "conversation": conv,
              "project": self._project_brief(project) if project else None,
              "timeout": self.cfg["limits"]["bubble_timeout_seconds"]}
        mode = self.cfg["notifications"]["mode"]
        # The desktop cat only shows fire and a "!" (no text), so in 'auto' every
        # reminder is also a real GNOME notification you can read and answer.
        bubble = mode in ("both", "bubble") or (mode == "auto" and self.companion_present)
        system = mode in ("both", "system", "auto") or \
            (urgent and self.cfg["notifications"]["urgent_system_notification"])
        if bubble:
            self.emit_event(ev)
        if system:
            acts = [("default", "Open")]
            if project:
                acts.append(("start", "Start working"))
            if conv:
                acts.append(("make_project", "Make it a project"))
            acts += [("snooze", f"Snooze {self.cfg['limits']['default_snooze_minutes']} min"), ("dismiss", "Dismiss")]
            self.notifier.notify(nid, self.cfg["companion_name"], message, acts, urgent=urgent,
                                 sound=self.cfg["notifications"]["sound"])
        self.emit_state()

    def _on_system_action(self, nid, action):
        n = self.store.get_notification(nid)
        if not n:
            return
        if action == "start" and n["project_id"]:
            self.action("start_project", {"id": n["project_id"], "notification_id": nid})
        elif action == "make_project" and n["dedupe_key"].startswith("chat:"):
            self.action("chat_to_project", {"conversation_id": int(n["dedupe_key"].split(":")[1]),
                                            "notification_id": nid})
        elif action == "make_project" and n["dedupe_key"].startswith("chatdigest:"):
            self.action("chat_to_project", {"conversation_id": digest_conv_id(n["dedupe_key"]),
                                            "notification_id": nid})
        elif action == "snooze":
            self.action("snooze", {"notification_id": nid})
        elif action == "dismiss":
            self.action("dismiss", {"notification_id": nid})
        elif n["dedupe_key"].startswith("chat:"):
            self.action("open_dashboard", {"page": "chats"})
        else:
            self.action("open_dashboard", {"page": "project" if n["project_id"] else "today", "id": n["project_id"]})

    # -- state -----------------------------------------------------------------
    def _project_brief(self, p):
        if not p:
            return None
        nt = self.store.list_tasks(p["id"], pending_only=True, limit=1)
        return {"id": p["id"], "name": p["name"], "status": p["status"], "priority": p["priority"],
                "next_action": (nt[0]["title"] if nt else p.get("next_action")) or "",
                "next_task_id": nt[0]["id"] if nt else None,
                "has_dir": bool(p.get("directory")), "has_url": bool(p.get("conversation_url")),
                "deadline": p.get("deadline"), "category": p.get("category")}

    def top_project(self):
        rows = self.store.list_projects(statuses=("in_progress", "planned", "paused", "idea"), sort="smart", limit=1)
        return rows[0] if rows else None

    def build_state(self):
        t = int(time.time())
        s = self.store
        session = s.active_session()
        if session:
            focus = s.get_project(session["project_id"], with_tasks=False)
        else:
            focus = self.top_project()
        pending = s.unanswered_notifications()
        latest = pending[0] if pending and t - pending[0]["shown_at"] < 12 * 3600 else None
        night = self.is_night(t)
        brief = self._project_brief(focus)
        if latest:
            title, mood = latest["message"], "notification"
        elif night:
            key = ("night", self.cfg["personality"])
            title = self._greeting_cache.setdefault(key, self.say("late_night"))
            mood = "sleep"
        elif session and focus:
            title = f"Working on {focus['name']} · {humanize_delta(t - session['started_at'])}"
            mood = "idle"
        elif focus:
            ev = personality.greeting_event(t)
            key = (ev, focus["id"], self.cfg["personality"])
            title = self._greeting_cache.setdefault(key, self.say(ev, project=focus["name"],
                                                                  task=brief["next_action"]))
            mood = "idle"
        else:
            key = ("empty", self.cfg["personality"])
            title = self._greeting_cache.setdefault(key, self.say("greet_empty"))
            mood = "idle"
        if brief:
            subtitle = brief["next_action"] and f"Next: {brief['next_action']}" or brief["name"]
        else:
            subtitle = "Click me to add a project"
        return {
            "version": __version__,
            "time": t,
            "companion_name": self.cfg["companion_name"],
            "personality": self.cfg["personality"],
            "mood": mood,
            "night": night,
            "title": title,
            "subtitle": subtitle,
            "project": brief,
            "session": {"project_id": session["project_id"], "project_name": session["project_name"],
                        "started_at": session["started_at"]} if session else None,
            "unread": len(pending),
            "new_chats": s.stats()["new_chats"],
            "pending": {"id": latest["id"], "message": latest["message"], "project_id": latest["project_id"],
                        "event": latest["kind"]} if latest else None,
            "appearance": self.cfg["appearance"],
            "limits": {"bubble_timeout_seconds": self.cfg["limits"]["bubble_timeout_seconds"],
                       "default_snooze_minutes": self.cfg["limits"]["default_snooze_minutes"]},
            "paused_until": int(s.meta_get("paused_until", "0") or 0),
            "sprites_dir": str(paths.sprites_dir()),
            "capture_url": f"http://127.0.0.1:{self.cfg['capture']['port']}/",
        }

    def build_panel(self):
        t = int(time.time())
        s = self.store
        projects = s.list_projects(statuses=("in_progress", "planned", "paused", "idea"), sort="smart", limit=6)
        upcoming = []
        for r in s.list_reminders(include_disabled=False)[:6]:
            if r["next_fire_at"]:
                upcoming.append({"title": r["title"], "at": r["next_fire_at"],
                                 "when": humanize_until(r["next_fire_at"], t), "project_id": r["project_id"]})
        for p in s.list_projects(statuses=("in_progress", "planned", "paused", "idea"), sort="deadline", limit=10):
            if p["deadline"] and p["deadline"] - t < 30 * 86400:
                upcoming.append({"title": f"Deadline: {p['name']}", "at": p["deadline"],
                                 "when": humanize_until(p["deadline"], t), "project_id": p["id"]})
        upcoming.sort(key=lambda u: u["at"])
        return {
            "greeting": f"{personality.greeting_word(t)}{', ' + self.cfg['user_name'] if self.cfg['user_name'] else ''}!",
            "stats": s.stats(),
            "projects": [{"id": p["id"], "name": p["name"], "status": p["status"],
                          "status_label": db.STATUS_LABELS[p["status"]], "priority": p["priority"],
                          "next": p["first_task"] or p["next_action"] or "", "open_tasks": p["open_tasks"],
                          "idle": humanize_delta(t - p["last_activity_at"]),
                          "has_dir": bool(p["directory"]), "has_url": bool(p["conversation_url"])}
                         for p in projects],
            "tasks": [{"id": x["id"], "title": x["title"], "project": x["project_name"], "project_id": x["project_id"],
                       "due": humanize_until(x["due_at"], t) if x["due_at"] else ""}
                      for x in s.list_tasks(pending_only=True, limit=8)],
            "upcoming": upcoming[:6],
            "ideas": [{"id": i["id"], "text": i["text"][:140], "project": i["project_name"]}
                      for i in s.list_ideas(limit=5)],
            "pending": [{"id": n["id"], "message": n["message"], "project_id": n["project_id"]}
                        for n in s.unanswered_notifications()[:5]],
            "chats": self._panel_chats(t),
        }

    def _panel_chats(self, t):
        inbox = self.store.list_conversations(statuses=("inbox",), limit=60)
        inbox.sort(key=lambda c: (not chats.looks_like_project(c), -c["last_visit"]))
        return {"total": len(inbox), "items": [
            {"id": c["id"], "title": chats.display_title(c), "platform": c["platform"],
             "platform_label": chats.PLATFORM_LABEL.get(c["platform"], "AI"), "when": humanize_ago(c["last_visit"], t),
             "promising": chats.looks_like_project(c), "synced": bool(c["synced_at"])} for c in inbox[:4]]}

    def emit_state(self):
        """Coalesce bursts of changes into one signal."""
        if self._emit_pending:
            return
        self._emit_pending = GLib.timeout_add(150, self._do_emit_state)

    def _do_emit_state(self):
        self._emit_pending = 0
        try:
            js = json.dumps(self.build_state())
        except Exception:  # noqa: BLE001
            L.exception("building state failed")
            return GLib.SOURCE_REMOVE
        if js != self._last_state_json and self.conn:
            self._last_state_json = js
            self.conn.emit_signal(None, OBJECT_PATH, INTERFACE, "StateChanged", GLib.Variant("(s)", (js,)))
        return GLib.SOURCE_REMOVE

    def emit_event(self, ev):
        if self.conn:
            self.conn.emit_signal(None, OBJECT_PATH, INTERFACE, "Event", GLib.Variant("(s)", (json.dumps(ev),)))

    def react(self, event, mood=None, buttons=None, timeout=None, **ctx):
        msg = self.say(event, **ctx)
        ev = {"type": "reaction", "event": event, "mood": mood or personality.EVENT_MOOD.get(event, "idle"),
              "message": msg}
        if buttons:
            ev["buttons"] = buttons
            ev["timeout"] = timeout or 20
        self.emit_event(ev)
        return msg

    def data_changed(self):
        """Called after any write (D-Bus action, dashboard, capture server)."""
        self._greeting_cache.clear()
        self.reschedule()
        self.emit_state()
        return False

    # -- actions -------------------------------------------------------------------
    def _spawn(self, argv):
        try:
            subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True, close_fds=True)
            return True
        except OSError as e:
            L.error("failed to launch %s: %s", argv[0], e)
            return False

    def open_directory(self, directory):
        directory = os.path.expanduser(directory or "")
        if not directory or not os.path.isdir(directory):
            raise ValueError("Project folder not found")
        cmd = self.cfg["work"]["open_command"]
        if cmd == "auto":
            argv = ["code", directory] if shutil.which("code") else ["xdg-open", directory]
        elif cmd == "xdg-open":
            argv = ["xdg-open", directory]
        elif cmd == "code":
            argv = ["code", directory]
        else:
            parts = shlex.split(cmd)
            argv = [p.replace("{dir}", directory) for p in parts]
            if "{dir}" not in cmd:
                argv.append(directory)
        self._spawn(argv)

    def open_url(self, url):
        from .textutil import clean_url
        url = clean_url(url)
        if not url:
            raise ValueError("No valid conversation link")
        self._spawn(["xdg-open", url])

    def launch_dashboard(self, *args):
        exe = shutil.which("kushum-dashboard") or os.path.expanduser("~/.local/bin/kushum-dashboard")
        if os.path.exists(exe):
            return self._spawn([exe, *args])
        env_path = str(paths.app_dir())
        argv = [sys.executable, "-c", f"import sys; sys.path.insert(0, {env_path!r}); "
                "from kushum.ui.dashboard import main; sys.exit(main())", *args]
        return self._spawn(argv)

    def action(self, name, args):
        s = self.store
        t = int(time.time())
        a = args if isinstance(args, dict) else {}

        def pid():
            v = a.get("id") or a.get("project_id")
            if v is None:
                raise ValueError("project id required")
            p = s.get_project(int(v), with_tasks=False)
            if not p:
                raise ValueError("project not found")
            return p

        def mark_notification(status, until=None):
            nid = a.get("notification_id")
            if nid:
                s.set_notification_status(int(nid), status, until)
                if self.notifier:
                    self.notifier.withdraw(int(nid))    # answered from the cat: clear the banner

        result = {"ok": True}
        if name == "hello":
            last = int(s.meta_get("last_hello", "0") or 0)
            s.meta_set("last_hello", t)
            if t - last > 4 * 3600 and not self.is_night(t):
                GLib.timeout_add_seconds(2, lambda: (self.react("welcome_back"), False)[1])
            result["state"] = self.build_state()
            return result
        if name == "start_project":
            p = pid()
            if p["status"] in ("idea", "planned", "paused", "completed"):
                s.update_project(p["id"], status="in_progress")
            s.start_session(p["id"])
            s.touch_activity(p["id"], "started", "work session")
            mark_notification("acted")
            if p["directory"] and a.get("open", True):
                try:
                    self.open_directory(p["directory"])
                except ValueError as e:
                    result["warning"] = str(e)
            if p["conversation_url"] and self.cfg["work"]["open_conversation_on_start"]:
                self.open_url(p["conversation_url"])
            nt = s.list_tasks(p["id"], pending_only=True, limit=1)
            self.react("start_working", project=p["name"], task=nt[0]["title"] if nt else p["next_action"])
        elif name == "stop_session":
            sess = s.stop_session()
            if sess:
                self.react("stop_working", project=sess["project_name"])
        elif name == "complete_task":
            task = s.set_task_done(int(a["id"]), bool(a.get("done", True)))
            if a.get("done", True):
                self.react("task_done", task=task["title"], project=task["project_name"])
        elif name == "complete_project":
            p = pid()
            s.update_project(p["id"], status="completed")
            sess = s.active_session()
            if sess and sess["project_id"] == p["id"]:
                s.stop_session()
            self.react("project_done", project=p["name"])
        elif name == "set_status":
            p = pid()
            s.update_project(p["id"], status=a.get("status"))
            if a.get("status") == "completed":
                self.react("project_done", project=p["name"])
        elif name == "snooze":
            minutes = int(a.get("minutes") or self.cfg["limits"]["default_snooze_minutes"])
            minutes = max(1, min(minutes, 60 * 24 * 14))
            until = t + minutes * 60
            if a.get("notification_id"):
                mark_notification("snoozed", until)
            elif a.get("id") or a.get("project_id"):
                p = pid()
                s.update_project(p["id"], touch=False, snoozed_until=until)
            self.react("snoozed", when="in " + humanize_delta(minutes * 60))
            result["until"] = until
        elif name == "snooze_all":
            minutes = max(1, min(int(a.get("minutes") or 60), 60 * 24 * 7))
            s.meta_set("paused_until", t + minutes * 60)
            for n in s.unanswered_notifications():
                s.set_notification_status(n["id"], "snoozed", t + minutes * 60)
                if self.notifier:
                    self.notifier.withdraw(n["id"])
            self.react("snoozed", when="in " + humanize_delta(minutes * 60))
        elif name == "resume_all":
            s.meta_set("paused_until", 0)
        elif name == "dismiss":
            mark_notification("dismissed")
            if a.get("quiet") is not True:
                self.react("dismissed")
        elif name == "dismiss_all":
            for n in s.unanswered_notifications():
                s.set_notification_status(n["id"], "dismissed")
                if self.notifier:
                    self.notifier.withdraw(n["id"])
        elif name == "ignored":
            n = s.get_notification(int(a["notification_id"])) if a.get("notification_id") else None
            if n and n["status"] == "shown":
                # stays in the unread list (status 'ignored'), so the reminder is not lost
                s.conn.execute("UPDATE notifications SET status='ignored', responded_at=? WHERE id=?", (t, n["id"]))
                self.react("ignored", project=n.get("project_name") or "")
        elif name == "capture_idea":
            pid_ = int(a["project_id"]) if a.get("project_id") else None
            iid = s.add_idea(a.get("text", ""), pid_, a.get("source", "companion"))
            result["id"] = iid
            self.react("idea_captured")
        elif name == "add_project":
            fields = {k: v for k, v in a.items() if k in db.PROJECT_TEXT_FIELDS or k in
                      ("priority", "status", "deadline", "conversation_url", "source_platform")}
            name_ = fields.pop("name", "")
            new_id = s.create_project(name_, **fields)
            for title in a.get("tasks") or []:
                s.add_task(new_id, title)
            result["id"] = new_id
            self.react("new_project", project=s.get_project(new_id, False)["name"])
        elif name == "add_task":
            p = pid()
            result["id"] = s.add_task(p["id"], a.get("title", ""), a.get("due_at"))
        elif name == "open_dir":
            p = pid()
            self.open_directory(p["directory"])
            s.touch_activity(p["id"], "opened", "project folder")
        elif name == "open_url":
            p = pid()
            self.open_url(p["conversation_url"])
        elif name == "chat_to_project":
            conv = s.get_conversation(int(a["conversation_id"]))
            if not conv:
                raise ValueError("conversation not found")
            if conv["status"] == "linked" and conv["project_id"] and s.get_project(conv["project_id"], False):
                result["id"] = conv["project_id"]
            else:
                new_id = chats.create_project_from(s, conv)
                result["id"] = new_id
                self.react("chat_imported", project=s.get_project(new_id, False)["name"])
            mark_notification("acted")
        elif name == "chat_ignore":
            s.set_conversation_status(int(a["conversation_id"]), "ignored")
            mark_notification("dismissed")
        elif name == "chat_link":
            p = pid()
            s.link_conversation(int(a["conversation_id"]), p["id"])
            s.touch_activity(p["id"], "chat", "linked a conversation")
        elif name == "open_conversation":
            conv = s.get_conversation(int(a["conversation_id"]))
            if not conv:
                raise ValueError("conversation not found")
            self.open_url(conv["url"])
        elif name == "scan_chats":
            if self._scan_id:
                GLib.source_remove(self._scan_id)
                self._scan_id = 0
            self.scan_history()
        elif name == "open_dashboard":
            argv = []
            if a.get("page"):
                argv += ["--page", str(a["page"])]
            if a.get("id"):
                argv += ["--project", str(int(a["id"]))]
            self.launch_dashboard(*argv)
            return result
        elif name == "quick_capture":
            self.launch_dashboard("--quick-capture")
            return result
        elif name == "open_capture_page":
            self._spawn(["xdg-open", f"http://127.0.0.1:{self.cfg['capture']['port']}/setup"])
            return result
        elif name == "set_personality":
            if a.get("name") in config.PERSONALITIES:
                self.cfg = config.update({"personality": a["name"]})
                self.react("welcome_back")
        elif name == "test_reminder":
            top = self.top_project()
            if a.get("project_id"):                 # optional: a specific project for the test
                top = s.get_project(int(a["project_id"]), False) or top
            elif a.get("message"):                  # a custom message about no particular project
                top = None
            msg = a.get("message") or self.say("inactive_2" if top else "greet_empty",
                                               project=top["name"] if top else "",
                                               days="3 days", task=(top or {}).get("first_task") or "")
            nid = s.record_notification(f"test:{t}:{os.getpid()}", "custom", msg, self.cfg["personality"],
                                        project_id=top["id"] if top else None, at=t)
            self._deliver(nid, {"event": "custom", "project_id": top["id"] if top else None},
                          msg, a.get("mood") or "attention", s.get_project(top["id"], False) if top else None)
        elif name == "reload":
            self._on_config_changed()
        elif name == "backup":
            result["path"] = str(backup.make_backup(self.store, self.cfg["backup"]["keep"], "manual"))
            return result
        elif name == "quit":
            L.info("quit requested")
            try:
                with open(quit_flag_path(), "w") as f:
                    f.write(str(t))
            except OSError:
                pass
            self.conn.emit_signal(None, OBJECT_PATH, INTERFACE, "Quitting", None)
            self.conn.flush_sync(None)
            GLib.timeout_add(300, lambda: (self.loop.quit(), False)[1])
            return result
        else:
            raise ValueError(f"unknown action {name}")
        GLib.idle_add(self.data_changed)
        return result

    # -- D-Bus dispatch -------------------------------------------------------------
    def _on_call(self, conn, sender, path, iface, method, params, invocation):
        try:
            if method == "GetState":
                out = json.dumps(self.build_state())
            elif method == "GetPanel":
                out = json.dumps(self.build_panel())
            elif method == "Ping":
                out = f"{APP_NAME} {__version__}"
            elif method == "Action":
                name, args_json = params.unpack()
                try:
                    args = json.loads(args_json) if args_json else {}
                except ValueError:
                    args = {}
                try:
                    out = json.dumps(self.action(name, args))
                except (ValueError, KeyError, TypeError) as e:
                    out = json.dumps({"ok": False, "error": str(e)})
            else:
                invocation.return_dbus_error("org.freedesktop.DBus.Error.UnknownMethod", method)
                return
            invocation.return_value(GLib.Variant("(s)", (out,)))
        except Exception as e:  # noqa: BLE001
            L.exception("D-Bus call %s failed", method)
            invocation.return_dbus_error("io.github.kushum.Error", str(e))


def main():
    log.setup()
    try:
        Service().run()
    except Exception:  # noqa: BLE001
        L.exception("fatal error")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
