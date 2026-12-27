"""freedesktop.org desktop notifications over D-Bus (used when the shell
companion is not running, or for urgent deadline alerts)."""
from gi.repository import Gio, GLib

from . import log, paths

L = log.get("notifier")

NAME = "org.freedesktop.Notifications"
PATH = "/org/freedesktop/Notifications"


class Notifier:
    def __init__(self, conn, on_action):
        self.conn = conn
        self.on_action = on_action          # (notification_db_id, action_key)
        self.map = {}                       # freedesktop id -> db id
        self._subs = [
            conn.signal_subscribe(NAME, NAME, "ActionInvoked", PATH, None, Gio.DBusSignalFlags.NONE,
                                  self._on_action, None),
            conn.signal_subscribe(NAME, NAME, "NotificationClosed", PATH, None, Gio.DBusSignalFlags.NONE,
                                  self._on_closed, None),
        ]

    def close(self):
        for s in self._subs:
            self.conn.signal_unsubscribe(s)

    def notify(self, db_id, summary, body, actions=(), urgent=False, sound=False):
        self.withdraw(db_id)                # a repeat replaces the earlier banner
        acts = []
        for key, label in actions:
            acts += [key, label]
        hints = {
            "desktop-entry": GLib.Variant("s", "io.github.kushum.Dashboard"),
            "urgency": GLib.Variant("y", 2 if urgent else 1),
            "image-path": GLib.Variant("s", str(paths.sprites_dir() / "icon.png")),
        }
        if not sound:
            hints["suppress-sound"] = GLib.Variant("b", True)
        params = GLib.Variant("(susssasa{sv}i)", ("KushumPulse", 0, str(paths.sprites_dir() / "icon.png"),
                                                  summary, body, acts, hints, -1))

        def done(conn, res):
            try:
                (nid,) = conn.call_finish(res).unpack()
                self.map[nid] = db_id
            except GLib.Error as e:
                L.warning("desktop notification failed: %s", e.message)

        self.conn.call(NAME, PATH, NAME, "Notify", params, GLib.VariantType("(u)"),
                       Gio.DBusCallFlags.NONE, 5000, None, done)

    def withdraw(self, db_id):
        """Close the desktop notification(s) shown for this reminder, if any."""
        for nid, did in list(self.map.items()):
            if did == db_id and db_id:
                self.map.pop(nid, None)
                self.conn.call(NAME, PATH, NAME, "CloseNotification", GLib.Variant("(u)", (nid,)), None,
                               Gio.DBusCallFlags.NONE, 3000, None, None)

    def _on_action(self, conn, sender, path, iface, signal, params, data):
        nid, action = params.unpack()
        if nid in self.map:
            self.on_action(self.map[nid], action)

    def _on_closed(self, conn, sender, path, iface, signal, params, data):
        nid, _reason = params.unpack()
        self.map.pop(nid, None)
