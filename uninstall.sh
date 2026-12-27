#!/usr/bin/env bash
# KushumPulse: uninstaller.
#
#   uninstall.sh           remove the app, keep your projects/settings/backups
#   uninstall.sh --purge   also delete all KushumPulse data (asks for confirmation)
set -uo pipefail

MARK="KushumPulse (installed by install.sh)"
UUID="kushum@kushum.github.io"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
CONF="${XDG_CONFIG_HOME:-$HOME/.config}"
STATE="${XDG_STATE_HOME:-$HOME/.local/state}"
BIN="$HOME/.local/bin"
UNIT="kushum-pulse.service"
PURGE=0
[[ "${1:-}" == "--purge" ]] && PURGE=1

say() { printf '\033[1;35m🐾 %s\033[0m\n' "$*"; }
rm_ours() {   # remove only files that carry our marker
    for f in "$@"; do
        if [[ -e "$f" ]] && grep -qF "$MARK" "$f" 2>/dev/null; then
            rm -f "$f" && echo "   removed $f"
        fi
    done
}

say "Stopping KushumPulse"
systemctl --user disable --now "$UNIT" 2>/dev/null
rm_ours "$CONF/systemd/user/$UNIT" "$DATA/dbus-1/services/io.github.kushum.Pulse.service"
systemctl --user daemon-reload 2>/dev/null
systemctl --user reset-failed "$UNIT" 2>/dev/null

say "Removing the desktop cat"
gnome-extensions disable "$UUID" 2>/dev/null
/usr/bin/python3 - "$UUID" <<'EOF' 2>/dev/null
import sys
from gi.repository import Gio
uuid = sys.argv[1]
s = Gio.Settings.new("org.gnome.shell")
en = list(s.get_strv("enabled-extensions"))
if uuid in en:
    s.set_strv("enabled-extensions", [e for e in en if e != uuid])
Gio.Settings.sync()
EOF
EXT="$DATA/gnome-shell/extensions/$UUID"
if [[ -f "$EXT/metadata.json" ]] && grep -q "$UUID" "$EXT/metadata.json"; then
    rm -rf "$EXT" && echo "   removed $EXT"
fi

say "Removing launchers and menu entries"
rm_ours "$BIN/kushum" "$BIN/kushum-dashboard" "$DATA/applications/io.github.kushum.Dashboard.desktop"
rm -f "$DATA/icons/hicolor/256x256/apps/kushum.png"
rm -f "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/kushum-quit"

say "Removing application files"
if [[ -f "$DATA/kushum/app/.kushum-install" ]]; then
    rm -rf "$DATA/kushum/app" && echo "   removed $DATA/kushum/app"
fi
rm -rf "$DATA/kushum/browser-extension"

if [[ $PURGE -eq 1 ]]; then
    read -r -p "Delete ALL KushumPulse data (projects, ideas, reminders, backups, settings)? Type 'delete' to confirm: " ans
    if [[ "$ans" == "delete" ]]; then
        rm -rf "$DATA/kushum" "$CONF/kushum" "$STATE/kushum"
        say "All KushumPulse data deleted."
    else
        say "Kept your data."
    fi
else
    echo
    say "KushumPulse is uninstalled. Your data is kept in:"
    echo "   $DATA/kushum (projects database and backups)"
    echo "   $CONF/kushum (settings)"
    echo "   Reinstalling later picks it up again. To delete it: uninstall.sh --purge"
fi
echo "   Remove “KushumPulse” from Firefox yourself (about:addons), if you added it."
echo "   If the cat is still visible, it disappears at your next login."
