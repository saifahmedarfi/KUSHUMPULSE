"""Import projects from exported AI conversations or pasted text. Everything is parsed locally."""
import threading

from gi.repository import Adw, Gio, GLib, Gtk

from .. import importers
from ..parse import split_transcript, structure
from .common import esc, fmt_date, label, text_view, toast, tv_text

HELP = ("<b>ChatGPT</b>: Settings → Data controls → Export data, then pick the zip or conversations.json.\n"
        "<b>Claude</b>: Settings → Privacy → Export data, then pick the zip or conversations.json.\n"
        "<b>Gemini</b>: Google Takeout → “My Activity” (Gemini Apps), then pick MyActivity.json/.html.\n"
        "Markdown, text and HTML files of a single conversation also work.")


class ImportPage(Adw.NavigationPage):
    def __init__(self, win):
        super().__init__(title="Import", tag="import")
        self.win = win
        self.convs = []
        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar())
        page = Adw.PreferencesPage()

        g = Adw.PreferencesGroup(title="From your browser",
                                 description="The best way: open the conversation, then click “Capture to KushumPulse”.")
        row = Adw.ActionRow(title="Set up browser capture", subtitle="The KushumPulse Firefox extension syncs your chats automatically")
        b = Gtk.Button(label="Open setup", valign=Gtk.Align.CENTER)
        b.connect("clicked", lambda *_: self.win.backend.action("open_capture_page"))
        row.add_suffix(b)
        g.add(row)
        page.add(g)

        g = Adw.PreferencesGroup(title="From an export file")
        g.add(label(HELP, "dim-label", wrap=True, markup=True))
        row = Adw.ActionRow(title="Choose export file…")
        self.file_btn = Gtk.Button(label="Choose…", valign=Gtk.Align.CENTER)
        self.file_btn.add_css_class("suggested-action")
        self.file_btn.connect("clicked", lambda *_: self._choose())
        row.add_suffix(self.file_btn)
        self.spinner = Adw.Spinner(visible=False)
        row.add_suffix(self.spinner)
        g.add(row)
        page.add(g)

        self.conv_group = Adw.PreferencesGroup(title="Conversations", visible=False)
        self.search = Gtk.SearchEntry(placeholder_text="Filter conversations", hexpand=True)
        self.search.connect("search-changed", lambda *_: self._render())
        self.conv_group.add(self.search)
        self.conv_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, margin_top=8)
        self.conv_list.add_css_class("boxed-list")
        self.conv_group.add(self.conv_list)
        page.add(self.conv_group)

        g = Adw.PreferencesGroup(title="Paste a conversation",
                                 description="Paste text from any chat. “User:” / “Assistant:” markers help but aren't required.")
        self.paste_title = Adw.EntryRow(title="Title (optional)")
        g.add(self.paste_title)
        self.paste_url = Adw.EntryRow(title="Conversation link (optional)")
        g.add(self.paste_url)
        self.paste = text_view("", 160)
        self.paste.set_margin_top(8)
        g.add(self.paste)
        b = Gtk.Button(label="Analyze & review", halign=Gtk.Align.END, margin_top=8)
        b.add_css_class("suggested-action")
        b.connect("clicked", lambda *_: self._analyze_paste())
        g.add(b)
        page.add(g)

        tv.set_content(page)
        self.set_child(tv)

    def refresh(self):
        pass

    def _choose(self):
        dlg = Gtk.FileDialog(title="Choose an AI conversation export")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        f = Gtk.FileFilter()
        f.set_name("Exports (zip, json, html, md, txt)")
        for pat in ("*.zip", "*.json", "*.html", "*.htm", "*.md", "*.markdown", "*.txt"):
            f.add_pattern(pat)
        filters.append(f)
        dlg.set_filters(filters)

        def done(d, res):
            try:
                file = d.open_finish(res)
            except GLib.Error:
                return
            if file and file.get_path():
                self._load(file.get_path())
        dlg.open(self.win, None, done)

    def _load(self, path):
        self.file_btn.set_sensitive(False)
        self.spinner.set_visible(True)

        def work():
            try:
                convs = importers.load_file(path)
                err = None
            except Exception as e:  # noqa: BLE001 - importers raise various parse errors
                convs, err = [], str(e)
            GLib.idle_add(self._loaded, convs, err)
        threading.Thread(target=work, daemon=True).start()

    def _loaded(self, convs, err):
        self.file_btn.set_sensitive(True)
        self.spinner.set_visible(False)
        if err:
            toast(self, f"Couldn't read that file: {err[:140]}", 6)
            return False
        self.convs = sorted(convs, key=lambda c: c.get("created") or 0, reverse=True)
        if not self.convs:
            toast(self, "No conversations found in that file")
            return False
        if len(self.convs) == 1:
            self._open(self.convs[0])
            return False
        self.conv_group.set_visible(True)
        self.conv_group.set_description(f"{len(self.convs)} found. Pick the one that holds your project idea.")
        self._render()
        return False

    def _render(self):
        lb = self.conv_list
        while (c := lb.get_first_child()) is not None:
            lb.remove(c)
        q = self.search.get_text().strip().lower()
        shown = 0
        for c in self.convs:
            if q and q not in (c.get("title") or "").lower():
                continue
            shown += 1
            if shown > 300:
                lb.append(Adw.ActionRow(title="…refine the filter to see more"))
                break
            sub = " · ".join(x for x in (c.get("platform", ""), fmt_date(c.get("created")),
                                          f"{len(c.get('messages') or [])} messages") if x)
            row = Adw.ActionRow(title=esc(c.get("title") or "Untitled"), subtitle=sub, activatable=True)
            row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            row.connect("activated", lambda *_r, conv=c: self._open(conv))
            lb.append(row)

    def _open(self, conv):
        draft = structure(conv.get("messages") or [], conv.get("title", ""), conv.get("url", ""),
                          conv.get("platform", ""))
        if conv.get("platform") in ("chatgpt", "claude", "gemini"):
            draft["source_platform"] = conv["platform"]
        draft["_raw"] = {"messages": conv.get("messages") or [], "platform": conv.get("platform", ""),
                         "url": conv.get("url", ""), "title": conv.get("title", "")}
        self.win.open_new_project(draft)

    def _analyze_paste(self):
        text = tv_text(self.paste).strip()
        if len(text) < 10:
            toast(self, "Paste some conversation text first")
            return
        msgs = split_transcript(text) or [{"role": "assistant", "text": text}]
        draft = structure(msgs, self.paste_title.get_text().strip(), self.paste_url.get_text().strip())
        if not draft.get("conversation_url"):
            draft["source_platform"] = "manual"
        draft["_raw"] = {"messages": msgs, "platform": draft["source_platform"], "url": draft.get("conversation_url", ""),
                         "title": draft.get("name", "")}
        self.win.open_new_project(draft)
