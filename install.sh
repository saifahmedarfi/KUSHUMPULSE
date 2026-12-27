#!/usr/bin/env bash
# KushumPulse: user-level installer (no root needed).
#
#   ./install.sh            install or update
#   ./install.sh --no-start install without starting the backend
#
# Installs only into your home directory:
#   ~/.local/share/kushum/app                         application code + assets
#   ~/.local/share/kushum/browser-extension/          Firefox extension (KushumPulse)
#   ~/.local/bin/kushum, kushum-dashboard             launchers
#   ~/.config/systemd/user/kushum-pulse.service     backend service (autostart)
#   ~/.local/share/dbus-1/services/io.github.kushum.Pulse.service
#   ~/.local/share/applications/io.github.kushum.Dashboard.desktop
#   ~/.local/share/icons/hicolor/256x256/apps/kushum.png
#   ~/.local/share/gnome-shell/extensions/kushum@kushum.github.io  the desktop cat
# Your data (~/.local/share/kushum/*.db, ~/.config/kushum) is never overwritten.
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
MARK="KushumPulse (installed by install.sh)"
PY=/usr/bin/python3
UUID="kushum@kushum.github.io"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
CONF="${XDG_CONFIG_HOME:-$HOME/.config}"
APP="$DATA/kushum/app"
BIN="$HOME/.local/bin"
UNIT_DIR="$CONF/systemd/user"
UNIT="kushum-pulse.service"
EXT_DIR="$DATA/gnome-shell/extensions/$UUID"
START=1
KEEP_BACKEND=0
for a in "$@"; do
    case "$a" in
        --no-start) START=0 ;;
        --keep-backend) KEEP_BACKEND=1 ;;   # used by tools/live-ui-update.sh when no Python changed
    esac
done

say()  { printf '\033[1;35m🐾 %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m⚠  %s\033[0m\n' "$*" >&2; }
die()  { printf '\033[1;31m✘ %s\033[0m\n' "$*" >&2; exit 1; }

# Refuse to overwrite a file we didn't create (preserve the user's own files).
ours_or_absent() {
    [[ ! -e "$1" ]] || grep -qF "$MARK" "$1" 2>/dev/null
}
write_file() {   # path, content (via stdin)
    local f="$1"
    if ! ours_or_absent "$f"; then
        warn "not touching existing $f (not created by KushumPulse)"
        cat > /dev/null
        return 1
    fi
    mkdir -p "$(dirname "$f")"
    cat > "$f.kushum-tmp" && mv -f "$f.kushum-tmp" "$f"
}

# ---------------------------------------------------------------- checks
say "Checking requirements"
[[ $EUID -ne 0 ]] || die "Run this as your normal user, not root."
[[ -x $PY ]] || die "$PY not found."
$PY - <<'EOF' || die "GTK4/Libadwaita Python bindings missing. Install with: sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1"
import sys, gi
assert sys.version_info >= (3, 10)
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, Gio, GLib
EOF
command -v systemctl >/dev/null || die "systemd is required."
command -v glib-compile-schemas >/dev/null || die "glib-compile-schemas missing (package libglib2.0-bin)."
SHELL_MAJOR=""
if command -v gnome-shell >/dev/null; then
    SHELL_MAJOR="$(gnome-shell --version | awk '{print $NF}' | cut -d. -f1)"
    say "GNOME Shell $SHELL_MAJOR detected"
else
    warn "GNOME Shell not found: the floating cat won't be available, reminders will use desktop notifications."
fi

# ---------------------------------------------------------------- stop old backend
if [[ $KEEP_BACKEND -eq 0 ]] && systemctl --user is-active --quiet "$UNIT" 2>/dev/null; then
    say "Stopping running backend for the update"
    systemctl --user stop "$UNIT" || true
fi

# ---------------------------------------------------------------- application code
FIRST_INSTALL=1
[[ -d "$APP" ]] && FIRST_INSTALL=0

say "Installing application to $APP"
mkdir -p "$DATA/kushum"
chmod 700 "$DATA/kushum"
rm -rf "$APP.new"
mkdir -p "$APP.new"
tar -C "$SRC" --exclude='__pycache__' --exclude='*.pyc' --exclude='.pytest_cache' \
    --exclude='assets/animations' --exclude='assets/character' \
    -cf - kushum assets tools/make_sprites.py tools/bundle_extension.py tools/live-ui-update.sh tools/sign_firefox.sh tools/xpi_version.py get.sh install.sh uninstall.sh README.md 2>/dev/null \
    | tar -C "$APP.new" -xf -
echo "$MARK" > "$APP.new/.kushum-install"
rm -rf "$APP.old"
[[ -d "$APP" ]] && mv "$APP" "$APP.old"
mv "$APP.new" "$APP"
rm -rf "$APP.old"

# ---------------------------------------------------------------- browser extensions
say "Preparing the Firefox extension"
$PY "$SRC/tools/build_browser_ext.py" >/dev/null 2>&1 || \
    [[ -f "$SRC/browser-extension/build/firefox/manifest.json" ]] || die "could not build the Firefox extension"
BX="$DATA/kushum/browser-extension"
mkdir -p "$BX"
rm -rf "$BX/firefox" "$BX/chromium" "$BX/kushumpulse-firefox.zip"
cp -r "$SRC/browser-extension/build/firefox" "$BX/"
cp "$SRC/browser-extension/build/kushumpulse-firefox.zip" "$BX/"
cp "$SRC/browser-extension/amo-metadata.json" "$BX/" 2>/dev/null || true
# the Mozilla-signed add-on shipped in the repo (browser-extension/dist) is offered at
# http://127.0.0.1:47321/setup; a newer one signed locally with tools/sign_firefox.sh is kept
SHIPPED="$SRC/browser-extension/dist/kushumpulse.xpi"
if [[ -f "$SHIPPED" ]] && [[ "$($PY "$SRC/tools/xpi_version.py" --newer "$SHIPPED" "$BX/kushumpulse.xpi")" == 1 ]]; then
    cp "$SHIPPED" "$BX/kushumpulse.xpi"
fi

# ---------------------------------------------------------------- launchers
say "Installing launchers to $BIN"
mkdir -p "$BIN"
write_file "$BIN/kushum" <<EOF || true
#!/bin/sh
# $MARK
export PYTHONPATH="$APP\${PYTHONPATH:+:\$PYTHONPATH}"
exec $PY -P -m kushum.cli "\$@"
EOF
write_file "$BIN/kushum-dashboard" <<EOF || true
#!/bin/sh
# $MARK
export PYTHONPATH="$APP\${PYTHONPATH:+:\$PYTHONPATH}"
exec $PY -P -m kushum.ui.dashboard "\$@"
EOF
chmod 755 "$BIN/kushum" "$BIN/kushum-dashboard" 2>/dev/null || true

# ---------------------------------------------------------------- systemd + D-Bus
say "Installing backend service ($UNIT)"
write_file "$UNIT_DIR/$UNIT" <<EOF
# $MARK
[Unit]
Description=KushumPulse backend (desktop cat companion)
Documentation=file://$APP/README.md
PartOf=graphical-session.target
After=graphical-session.target
StartLimitIntervalSec=300
StartLimitBurst=6

[Service]
Type=dbus
BusName=io.github.kushum.Pulse
Environment=PYTHONPATH=$APP
Environment=PYTHONUNBUFFERED=1
ExecStart=$PY -P -m kushum.cli service
# a crash is restarted; "Quit" exits cleanly and stays quit
Restart=on-failure
RestartSec=3
Nice=5
MemoryMax=400M
NoNewPrivileges=yes

[Install]
WantedBy=graphical-session.target
EOF
write_file "$DATA/dbus-1/services/io.github.kushum.Pulse.service" <<EOF
# $MARK
[D-BUS Service]
Name=io.github.kushum.Pulse
Exec=$BIN/kushum service
SystemdService=$UNIT
EOF

# ---------------------------------------------------------------- desktop integration
say "Adding KushumPulse to the app menu"
mkdir -p "$DATA/icons/hicolor/256x256/apps"
cp "$APP/assets/sprites/icon.png" "$DATA/icons/hicolor/256x256/apps/kushum.png"
write_file "$DATA/applications/io.github.kushum.Dashboard.desktop" <<EOF
[Desktop Entry]
# $MARK
Type=Application
Name=KushumPulse
GenericName=Project companion
Comment=Your desktop cat that keeps your projects alive
Exec=$BIN/kushum-dashboard
Icon=kushum
Terminal=false
Categories=Office;ProjectManagement;Utility;
Keywords=projects;reminders;cat;ideas;tasks;research;capture;
StartupNotify=true
StartupWMClass=io.github.kushum.Dashboard
X-GNOME-UsesNotifications=true
Actions=quick-capture;new-project;import;settings;show;quit;

[Desktop Action quick-capture]
Name=Quick capture an idea
Exec=$BIN/kushum-dashboard --quick-capture

[Desktop Action new-project]
Name=New project
Exec=$BIN/kushum-dashboard --page new-project

[Desktop Action import]
Name=Import a conversation
Exec=$BIN/kushum-dashboard --page import

[Desktop Action settings]
Name=Settings
Exec=$BIN/kushum-dashboard --page settings

[Desktop Action show]
Name=Start / show the cat
Exec=sh -c '$BIN/kushum start; $BIN/kushum show'

[Desktop Action quit]
Name=Quit KushumPulse (until next login)
Exec=$BIN/kushum quit
EOF

# ---------------------------------------------------------------- GNOME Shell extension
if [[ -n "$SHELL_MAJOR" ]]; then
    say "Installing the desktop cat (GNOME Shell extension)"
    rm -rf "$EXT_DIR.new"
    # one bundled extension.js, so a live reload refreshes all shell-side code
    $PY "$SRC/tools/bundle_extension.py" "$SRC/gnome-extension/$UUID" "$EXT_DIR.new" >/dev/null
    mkdir -p "$EXT_DIR.new/sprites"
    cp "$APP"/assets/sprites/*.png "$APP"/assets/sprites/*.json "$EXT_DIR.new/sprites/"
    # compatibility: declare the running GNOME version if it is newer than the tested list
    $PY - "$EXT_DIR.new/metadata.json" "$SHELL_MAJOR" <<'EOF'
import json, sys
p, major = sys.argv[1], sys.argv[2]
m = json.load(open(p))
if major not in m["shell-version"] and int(major) > max(int(v) for v in m["shell-version"]):
    m["shell-version"].append(major)
    json.dump(m, open(p, "w"), indent=2)
    print(f"   note: GNOME {major} is newer than the tested versions; enabling anyway (recovery: kushum doctor)")
EOF
    glib-compile-schemas "$EXT_DIR.new/schemas"
    rm -rf "$EXT_DIR"
    mv "$EXT_DIR.new" "$EXT_DIR"
    # enable: adds our UUID to the list, keeping every other extension as it is
    if ! gnome-extensions enable "$UUID" 2>/dev/null; then
        $PY - "$UUID" <<'EOF'
import sys
from gi.repository import Gio
uuid = sys.argv[1]
s = Gio.Settings.new("org.gnome.shell")
en = list(s.get_strv("enabled-extensions"))
if uuid not in en:
    s.set_strv("enabled-extensions", en + [uuid])
dis = list(s.get_strv("disabled-extensions"))
if uuid in dis:
    s.set_strv("disabled-extensions", [d for d in dis if d != uuid])
Gio.Settings.sync()
EOF
    fi
fi

# ---------------------------------------------------------------- start
systemctl --user daemon-reload || warn "could not reload systemd user units"
if [[ -e "$CONF/kushum/autostart-disabled" ]]; then
    warn "Autostart is turned off in KushumPulse settings; leaving the service disabled."
else
    systemctl --user enable "$UNIT" >/dev/null 2>&1 || warn "could not enable $UNIT"
fi
if [[ $KEEP_BACKEND -eq 1 ]] && systemctl --user is-active --quiet "$UNIT"; then
    say "Backend left running (no backend changes)"
elif [[ $START -eq 1 ]]; then
    rm -f "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/kushum-quit"
    systemctl --user restart "$UNIT"
    sleep 1.5
    systemctl --user is-active --quiet "$UNIT" && say "Backend running" || warn "Backend did not start: journalctl --user -u $UNIT"
fi

LOADED=0
if [[ -n "$SHELL_MAJOR" ]]; then
    STATE="$(gdbus call --session --dest org.gnome.Shell.Extensions --object-path /org/gnome/Shell/Extensions \
        --method org.gnome.Shell.Extensions.GetExtensionInfo "$UUID" 2>/dev/null | grep -o "'state': <[0-9.]*>" || true)"
    [[ "$STATE" == *"<1."* || "$STATE" == *"<1>"* ]] && LOADED=1
fi

echo
say "KushumPulse is installed."
echo "   • App menu: “KushumPulse” (dashboard).  Terminal: kushum --help"
echo "   • Shortcuts: Super+Shift+K panel · Super+Shift+I quick capture · Super+Alt+K hide/show"
echo "   • Firefox setup (chat sync + ideas): http://127.0.0.1:47321/setup"
# first install from a terminal: show the Firefox side (skipped when the add-on sent you here)
if [[ $FIRST_INSTALL -eq 1 && "${KUSHUM_FROM:-}" != firefox && $START -eq 1 ]] && \
   [[ -n "${WAYLAND_DISPLAY:-}${DISPLAY:-}" ]] && command -v xdg-open >/dev/null; then
    for _ in 1 2 3 4 5 6; do
        $PY -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:47321/api/health', timeout=1)" \
            >/dev/null 2>&1 && break
        sleep 0.5
    done
    xdg-open "http://127.0.0.1:47321/setup" >/dev/null 2>&1 || true
    echo "   • Opened the Firefox setup page: click “Install KushumPulse in Firefox”, then “Add”."
fi
if [[ "${KUSHUM_FROM:-}" == firefox ]]; then
    echo "   • Firefox: the KushumPulse add-on connects by itself now (its page turns green)."
fi
if [[ -n "$SHELL_MAJOR" && $LOADED -eq 0 ]]; then
    echo
    warn "GNOME Shell loads new extensions only at login: log out and back in once to see the cat."
    echo "   (Reminders already work as desktop notifications until then.)"
fi
