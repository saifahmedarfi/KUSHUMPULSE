"""Shared GTK helpers for the dashboard."""
import json
import time
from datetime import datetime

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from .. import BUS_NAME, INTERFACE, OBJECT_PATH  # noqa: E402
from ..schedule_util import humanize_ago, humanize_until  # noqa: E402


class BackendClient:
    """Talks to the daemon so the cat reacts; every call is optional."""

    def __init__(self):
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self._subs = []

    def action(self, name, **args):
        try:
            r = self.bus.call_sync(BUS_NAME, OBJECT_PATH, INTERFACE, "Action",
                                   GLib.Variant("(ss)", (name, json.dumps(args))), GLib.VariantType("(s)"),
                                   Gio.DBusCallFlags.NONE, 8000, None)
            return json.loads(r.unpack()[0])
        except GLib.Error as e:
            return {"ok": False, "error": e.message, "offline": True}

    def notify_changed(self):
        """Tell the daemon the database changed (reschedule + refresh the cat)."""
        return self.action("reload")

    def on_state_changed(self, cb):
        sid = self.bus.signal_subscribe(BUS_NAME, INTERFACE, "StateChanged", OBJECT_PATH, None,
                                        Gio.DBusSignalFlags.NONE, lambda *a: cb(), None)
        self._subs.append(sid)

    def close(self):
        for s in self._subs:
            self.bus.signal_unsubscribe(s)


def fmt_dt(ts):
    if not ts:
        return ""
    return datetime.fromtimestamp(ts).strftime("%a %d %b %Y, %H:%M")


def fmt_date(ts):
    if not ts:
        return ""
    return datetime.fromtimestamp(ts).strftime("%d %b %Y")


def ago(ts):
    return humanize_ago(ts, int(time.time()))


def until(ts):
    return humanize_until(ts, int(time.time()))


def label(text="", css=None, xalign=0.0, wrap=False, selectable=False, ellipsize=False, markup=False):
    lab = Gtk.Label(xalign=xalign)
    if markup:
        lab.set_markup(text)
    else:
        lab.set_text(text)
    if wrap:
        lab.set_wrap(True)
        lab.set_wrap_mode(2)  # WORD_CHAR
    if ellipsize:
        lab.set_ellipsize(3)  # END
    if selectable:
        lab.set_selectable(True)
    for c in (css or "").split():
        lab.add_css_class(c)
    return lab


def esc(s):
    return GLib.markup_escape_text(s or "")


def text_view(text="", height=90):
    tv = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=8, bottom_margin=8, left_margin=10,
                      right_margin=10, accepts_tab=False)
    tv.get_buffer().set_text(text or "")
    sw = Gtk.ScrolledWindow(min_content_height=height, max_content_height=max(height, 320),
                            propagate_natural_height=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
    sw.set_child(tv)
    sw.add_css_class("card")
    sw.text_view = tv
    return sw


def tv_text(sw):
    b = sw.text_view.get_buffer()
    return b.get_text(b.get_start_iter(), b.get_end_iter(), False)


def toast(widget, text, timeout=3):
    w = widget.get_root() if widget else None
    overlay = getattr(w, "toast_overlay", None)
    if overlay:
        t = Adw.Toast.new(text)
        t.set_timeout(timeout)
        overlay.add_toast(t)


def confirm(parent, heading, body, ok_label, destructive, on_ok):
    d = Adw.AlertDialog(heading=heading, body=body)
    d.add_response("cancel", "Cancel")
    d.add_response("ok", ok_label)
    if destructive:
        d.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE)
    else:
        d.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
    d.set_default_response("cancel" if destructive else "ok")
    d.connect("response", lambda dlg, r: on_ok() if r == "ok" else None)
    d.present(parent)


class DateTimeButton(Gtk.MenuButton):
    """A compact date (+ optional time) picker. value: epoch seconds or None."""

    def __init__(self, value=None, with_time=True, placeholder="No date"):
        super().__init__(valign=Gtk.Align.CENTER)
        self.with_time = with_time
        self.placeholder = placeholder
        self.callbacks = []
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=8, margin_bottom=8,
                      margin_start=8, margin_end=8)
        self.cal = Gtk.Calendar()
        box.append(self.cal)
        self.hour = Gtk.SpinButton.new_with_range(0, 23, 1)
        self.minute = Gtk.SpinButton.new_with_range(0, 59, 5)
        if with_time:
            tb = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER)
            tb.append(Gtk.Label(label="Time"))
            tb.append(self.hour)
            tb.append(Gtk.Label(label=":"))
            tb.append(self.minute)
            box.append(tb)
        bb = Gtk.Box(spacing=6, homogeneous=True)
        clear = Gtk.Button(label="Clear")
        clear.connect("clicked", lambda *_: (self.set_value(None), pop.popdown(), self._changed()))
        ok = Gtk.Button(label="Set")
        ok.add_css_class("suggested-action")
        ok.connect("clicked", lambda *_: (self._from_widgets(), pop.popdown(), self._changed()))
        bb.append(clear)
        bb.append(ok)
        box.append(bb)
        pop.set_child(box)
        self.set_popover(pop)
        self.set_value(value)

    def _changed(self):
        for cb in self.callbacks:
            cb(self.value)

    def _from_widgets(self):
        d = self.cal.get_date()
        h = int(self.hour.get_value()) if self.with_time else 23
        m = int(self.minute.get_value()) if self.with_time else 59
        dt = datetime(d.get_year(), d.get_month(), d.get_day_of_month(), h, m)
        self.set_value(int(dt.timestamp()))

    def set_value(self, v):
        self.value = int(v) if v else None
        if self.value:
            dt = datetime.fromtimestamp(self.value)
            self.cal.select_day(GLib.DateTime.new_local(dt.year, dt.month, dt.day, 0, 0, 0))
            self.hour.set_value(dt.hour)
            self.minute.set_value(dt.minute)
            self.set_label(dt.strftime("%d %b %Y, %H:%M") if self.with_time else dt.strftime("%d %b %Y"))
        else:
            now = datetime.now()
            self.hour.set_value(min(23, now.hour + 1))
            self.minute.set_value(0)
            self.set_label(self.placeholder)
