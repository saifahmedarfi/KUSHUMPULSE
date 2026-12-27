# KushumPulse

Kushum, a little cat that lives on your GNOME desktop, keeps your projects alive.
It reminds you to get back to unfinished work, picks up your ChatGPT / Claude / Gemini conversations from
Firefox on its own, and stays out of your way.

Everything is local: your projects live in a SQLite database on this computer, and nothing is sent
anywhere.

## Using it

| What | How |
|---|---|
| Open or close the cat's panel | click the cat, or **Super+Shift+K** |
| Quick-capture an idea | **Super+Shift+I**, or the panel's idea box |
| Hide or show the cat | **Super+Alt+K**, right-click the cat, or the top-bar cat icon |
| Move the cat | drag it; the position is remembered |
| Dashboard (projects, tasks, reminders, settings) | app menu → **KushumPulse**, or `kushum dashboard` |
| See chats found in Firefox | panel → **New AI chats**, or Dashboard → **AI chats** |
| Turn a chat into a project | **+** next to the chat, or **Make it a project** on the reminder |
| Save an idea from Firefox | KushumPulse toolbar button → idea box, or select text → right-click → **Add to KushumPulse as an idea** |
| Capture a conversation in full | KushumPulse toolbar button (**Alt+Shift+K**) → **Capture & edit** |
| Quit until the next login | right-click the cat → Quit, or `kushum quit` |
| Start again | open KushumPulse from the app menu, or `kushum start` |

From a terminal, `kushum --help` lists everything: `kushum list`, `kushum add "Name" --dir ~/code/x`,
`kushum idea "…"`, `kushum work 3`, `kushum stop`, `kushum status`, `kushum doctor --fix`,
`kushum set-photo photo.jpg`, `kushum show` and `kushum hide`.

## Firefox and your AI chats

KushumPulse works with Firefox only. There are two parts.

**1. Automatic, no setup needed.** KushumPulse watches Firefox's history file and picks out ChatGPT, Claude and
Gemini conversations: their titles, links, and how often you go back to them. It reads nothing else
from your history, and only from a temporary copy that is deleted right away. Chats you keep returning to,
or that read like a plan, are marked **looks like a project**. The cat then suggests one at a time (at most
every 6 hours, never during quiet hours): "“Saline” in Gemini seems important to you (on 6 different days).
Make it a project?". If a chat is already linked to a project, opening it counts as activity on that
project, so you won't get inactivity reminders for something you are working on.

**2. The KushumPulse Firefox extension (optional, adds the chat contents).** With it, each chat you open
on the three sites is sent to KushumPulse on this computer once it finishes loading. That lets KushumPulse fill in
objectives, research questions and next tasks when you make a project from it. The toolbar button
also shows whether the current chat is linked, has a **Make it a project** button and a quick idea box, and
has an auto-sync on/off switch.

Release Firefox only keeps add-ons that Mozilla has signed. Open <http://127.0.0.1:47321/setup> and use one
of these options:

* **Permanent:** create free API keys at <https://addons.mozilla.org/developers/addon/api/key/> and run
  `~/.local/share/kushum/app/tools/sign_firefox.sh`. It signs a private (unlisted) copy and opens it in
  Firefox to install. Only the extension code is uploaded to Mozilla, never your data.
* **Until Firefox restarts:** go to `about:debugging#/runtime/this-firefox`, choose *Load Temporary
  Add-on…*, and pick `~/.local/share/kushum/browser-extension/kushumpulse-firefox.zip` (press Ctrl+L in the
  file dialog to type the hidden path).

The extension reads only the open conversation on chatgpt.com, claude.ai and gemini.google.com (no
cookies, passwords or account access) and sends it only to 127.0.0.1. Without the extension you can still
use the bookmarklet on the setup page, import exports (ChatGPT/Claude `conversations.json` or the zip,
Gemini Takeout), or paste text in Dashboard → Import.

To turn any of this off, go to Dashboard → Settings → **AI chats (Firefox)**.

## Files

| Path | Contents |
|---|---|
| `~/.local/share/kushum/kushum.db` | your projects (SQLite) |
| `~/.local/share/kushum/backups/` | daily backups (14 kept) |
| `~/.config/kushum/settings.json` | settings (also editable in Dashboard → Settings) |
| `~/.local/state/kushum/kushum.log` | log |
| `~/.local/share/kushum/app/` | the application |
| `~/.local/share/gnome-shell/extensions/kushum@kushum.github.io/` | the desktop cat |
| `~/.config/systemd/user/kushum-pulse.service` | backend service |

## Architecture

* **GNOME Shell extension** (`gnome-extension/`): the floating cat (Kushum's cut-out head and tail, no
  background, no floating text), the glass panel, the fire-sprinkle and other animations,
  drag and position memory, and keyboard shortcuts. Wayland doesn't let normal windows stay on top or choose
  their own position, so the cat lives inside the shell.
* **Python backend** (`kushum/`, D-Bus `io.github.kushum.Pulse`): projects, the reminder engine
  (event-driven timers, no polling), personalities, notifications, the local capture server, and backups.
  It runs as a systemd user service and restarts automatically if it crashes.
* **Dashboard** (`kushum/ui/`): GTK4 + Libadwaita project manager.
* **Firefox history watcher** (`kushum/firefox.py`, `kushum/chats.py`): finds AI chats, event-driven via a
  file monitor on `places.sqlite-wal`, with at most one scan every 3 minutes.
* **Firefox extension** (`browser-extension/`): chat sync, capture, the idea box and the context menu.

## Install and uninstall

```
./install.sh                                   # user-level, no root
~/.local/share/kushum/app/uninstall.sh         # keeps your data
~/.local/share/kushum/app/uninstall.sh --purge # also deletes data (asks first)
```

After a GNOME upgrade, if the cat doesn't appear, run `kushum doctor --fix`. Reminders keep arriving as normal
notifications in the meantime.
