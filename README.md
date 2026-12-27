<p align="center">
  <img src="docs/hero.svg" width="100%" alt="Kushum, a black-and-white cat, floating among glass KushumPulse cards and little black-and-white flames">
</p>

<h1 align="center">KushumPulse</h1>

<p align="center">
  <b>A small cat on your GNOME desktop that won't let your projects go quiet.</b>
</p>

<p align="center">
  <img alt="GNOME Shell 46 to 50" src="https://img.shields.io/badge/GNOME_Shell-46%E2%80%9350-a98bff?style=for-the-badge&logo=gnome&logoColor=white">
  <img alt="Python 3" src="https://img.shields.io/badge/Python-3-5ee7ff?style=for-the-badge&logo=python&logoColor=white">
  <img alt="Firefox" src="https://img.shields.io/badge/Firefox-add--on-ff7ac6?style=for-the-badge&logo=firefoxbrowser&logoColor=white">
  <img alt="Local first" src="https://img.shields.io/badge/data-stays_local-7cf3c0?style=for-the-badge">
  <img alt="Version 1.0.0" src="https://img.shields.io/badge/version-1.0.0-ffd36e?style=for-the-badge">
</p>

<p align="center">
  <a href="#see-it">See it</a> ·
  <a href="#what-kushum-does">What Kushum does</a> ·
  <a href="#install">Install</a> ·
  <a href="#using-it">Using it</a> ·
  <a href="#firefox-and-your-ai-chats">Firefox</a> ·
  <a href="#your-data">Your data</a> ·
  <a href="#how-its-built">How it's built</a>
</p>

---

Side projects rarely end with a decision. They drift, and four months later you open the folder and
can't remember what the next step was.

KushumPulse puts Kushum on your desktop to stop that from happening. Kushum is a real black-and-white
cat, drawn as a cartoon that keeps their actual face: the white blaze, the black moustache patch, the
green eyes. They float over your windows with soft violet flames and a little glitter behind them, and
they blink, glance around, twitch an ear and swish their tail while you work. When something needs you,
a pink "! 3" badge shows how many reminders are waiting, their ears perk up and they sprinkle tiny
black-and-white flames. They never put text on top of your work.
Click them and a frosted glass panel opens with the reminder, your projects and a box for ideas.

Behind the cat there's a proper project tracker. It notices when a project has gone untouched, finds the
ChatGPT, Claude and Gemini conversations you keep going back to in Firefox, and offers to turn them into
projects. It all runs on your own computer. Nothing gets uploaded.

## See it

<p align="center">
  <img src="docs/showcase.svg" width="100%" alt="Real screenshots: the glass panel in dark and light mode, Kushum sprinkling flames with the unread badge, and the quick idea bar">
</p>

<table>
  <tr valign="top">
    <td align="center" width="33%"><img src="docs/shots/idle.png" alt="Kushum floating on the desktop, idle"><br><sub>Idle: just Kushum, floating</sub></td>
    <td align="center" width="33%"><img src="docs/shots/fire.png" alt="Kushum sprinkling black-and-white flames, with the pink badge counting unread reminders"><br><sub>A reminder arrives</sub></td>
    <td align="center" width="33%"><img src="docs/shots/menu.png" width="230" alt="The right-click menu"><br><sub>Right-click menu</sub></td>
  </tr>
  <tr>
    <td align="center" colspan="3"><img src="docs/shots/capture.png" alt="The quick idea bar"><br><sub>Super+Shift+I drops an idea in from anywhere</sub></td>
  </tr>
</table>

These are real screenshots from the extension, taken in a sandboxed test session with sample projects.

## What Kushum does

| Feature | What you get |
|---|---|
| **Floats, and stays out of the way** | Only Kushum's head and tail sit on the desktop: no window, no background, no floating text. Drag them anywhere and the spot is remembered. Hover and they lean in a little. |
| **Nudges you back to stalled work** | The reminder engine watches for projects you've stopped touching and nudges you with a desktop notification while Kushum sprinkles fire and counts what's unread. Three personalities set the tone and the pace: Gentle sticks to your settings, Strict checks in twice as often and repeats what you ignored, Chaotic pokes you at random every hour or two. Quiet hours are respected. |
| **Shows you what's next** | Click Kushum for the glass panel: today's greeting, the one thing to do now with a Start button, your active projects, and shortcuts for tasks, history, folders and settings. |
| **Catches ideas before they vanish** | Super+Shift+I opens a small idea bar over whatever you're doing. Enter saves, Esc closes. |
| **Picks up your AI chats** | From Firefox history it finds the ChatGPT, Claude and Gemini conversations you keep revisiting and suggests making them projects. The optional add-on brings in the chat itself, so a new project starts with objectives and next tasks already filled in. |
| **Knows when you're actually working** | Changing files in a project's folder, finishing a task or opening a linked chat all count as activity, so you don't get nagged about the thing you're in the middle of. |
| **Looks after your data** | One SQLite file, backed up daily (14 days kept), plus a GTK4 dashboard for everything the panel doesn't cover. |

## Install

Two pieces, one for each place you work: the desktop app (the cat, reminders and project tracker) and
the Firefox add-on (reads your ChatGPT, Claude and Gemini tabs). They find each other on their own. There's
no account, pairing code or token to copy.

**Starting from Firefox.** Install the add-on from [addons.mozilla.org/firefox/addon/kushumpulse](https://addons.mozilla.org/firefox/addon/kushumpulse/). Its welcome page, and the toolbar popup, notice that the
desktop app is missing and show one line to paste into a terminal (Ctrl+Alt+T):

```bash
curl -fsSL https://raw.githubusercontent.com/saifahmedarfi/KUSHUMPULSE/main/get.sh | bash
```

The page turns green by itself once the app is running, and chats start syncing straight away.

**Starting from the desktop.** Run the same line. On a first install it opens the add-on install page in
your browser when it finishes; click **Add** and the two are connected.

The installer works in your home folder and never needs root for itself. If the GTK4 and Libadwaita Python
bindings are missing, it names the packages for your distribution (apt, dnf, pacman or zypper) and asks
before running `sudo` to install them. You need GNOME Shell 46 to 50 for the floating cat. On other desktops
everything else works and reminders arrive as normal notifications.

GNOME loads a brand-new shell extension only at login, so after the very first install log out and back in
once. Kushum then shows up in the lower right corner of your screen. Reminders already work before that.

From a clone instead:

```bash
git clone https://github.com/saifahmedarfi/KUSHUMPULSE.git
cd KUSHUMPULSE
./install.sh                                   # user-level, no root
```

To update an installed copy while you keep working, without logging out:

```bash
tools/live-ui-update.sh        # rebuilds what changed and swaps it into the running session
```

It restarts only the parts that changed (the backend service, an open dashboard) and reloads the shell
extension in place. GNOME Shell itself keeps running. The very first time, the running copy is older than
the reload feature, so the script asks you to paste one line into Looking Glass (Alt+F2, `lg`); after that
it's automatic.

```bash
~/.local/share/kushum/app/uninstall.sh         # keeps your data
~/.local/share/kushum/app/uninstall.sh --purge # also deletes data (asks first)
```

After a GNOME upgrade, if the cat doesn't appear, run `kushum doctor --fix`. Reminders keep arriving as normal
notifications in the meantime.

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

The installer ships a Mozilla-signed copy of the add-on and opens <http://127.0.0.1:47321/setup> on a first
install, so you just click **Add**. You can open that page again at any time. If you build the add-on
yourself, Firefox needs it signed again:

* **Permanent:** create free API keys at <https://addons.mozilla.org/developers/addon/api/key/> and run
  `tools/sign_firefox.sh` (add `--listed` to publish it on addons.mozilla.org so anyone can find it there).
  Only the extension code is uploaded to Mozilla, never your data.
* **Until Firefox restarts:** go to `about:debugging#/runtime/this-firefox`, choose *Load Temporary
  Add-on…*, and pick `~/.local/share/kushum/browser-extension/kushumpulse-firefox.zip` (press Ctrl+L in the
  file dialog to type the hidden path).

The extension reads only the open conversation on chatgpt.com, claude.ai and gemini.google.com (no
cookies, passwords or account access) and sends it only to 127.0.0.1. Without the extension you can still
use the bookmarklet on the setup page, import exports (ChatGPT/Claude `conversations.json` or the zip,
Gemini Takeout), or paste text in Dashboard → Import.

To turn any of this off, go to Dashboard → Settings → **AI chats (Firefox)**.

## Your data

Everything is local: your projects live in a SQLite database on this computer, and nothing is sent
anywhere. The capture server only listens on 127.0.0.1, and the Firefox add-on only talks to it.

| Path | Contents |
|---|---|
| `~/.local/share/kushum/kushum.db` | your projects (SQLite) |
| `~/.local/share/kushum/backups/` | daily backups (14 kept) |
| `~/.config/kushum/settings.json` | settings (also editable in Dashboard → Settings) |
| `~/.local/state/kushum/kushum.log` | log |
| `~/.local/share/kushum/app/` | the application |
| `~/.local/share/gnome-shell/extensions/kushum@kushum.github.io/` | the desktop cat |
| `~/.config/systemd/user/kushum-pulse.service` | backend service |

## How it's built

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

Kushum's look comes from ten cartoon drawings of the same face (open, half-closed and closed eyes, asleep,
happy, glancing left and right, ears perked or flicked) in `assets/character/`. `tools/make_character.py`
builds every animation frame from them by blending only the eye or ear region of one drawing into the base
face, and checks that nothing else changes, so the face stays the same in every frame. It also draws the
violet flames, glitter and tail, and writes per-state frames, sprite sheets and preview GIFs to
`assets/animations/`. The timing lives in `assets/animations/sequences.json`, which you can edit by hand.
Everything uses numpy and Pillow only. `kushum set-photo` still works for a photo of your own cat
(through `tools/make_sprites.py`).

<details>
<summary>About the README art</summary>

`docs/kushum-vector.svg` and `docs/kushum-vector-blink.svg` are colour vector traces of Kushum's cartoon
face, eyes open and closed. `tools/make_readme_art.py`
builds the two animated images from it and from the screenshots in `docs/shots/`, using plain CSS
animation inside the SVG, so they move on GitHub without any scripts. If your system asks for reduced
motion, they stay still.

</details>

<p align="center">
  <img src="docs/kushum-vector.svg" width="64" alt="Kushum"><br>
  <sub>Made for Kushum, who would rather you finished things.</sub>
</p>
