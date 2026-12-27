#!/usr/bin/env bash
# KushumPulse one-line installer.
#
#   curl -fsSL https://raw.githubusercontent.com/saifahmedarfi/KUSHUMPULSE/main/get.sh | bash
#
# Downloads KushumPulse from GitHub and runs its normal user-level install
# (install.sh: ~/.local, a systemd user service, the GNOME Shell extension).
# If the GTK 4 / libadwaita Python bindings are missing it offers to install them
# with your package manager, which is the only step that asks for sudo, and only
# after you say yes. Running it again updates an existing install.
#
# Environment: KUSHUM_REF (branch or tag, default main), KUSHUM_FROM=firefox (set
# by the Firefox add-on's welcome page, so the installer doesn't send you back
# to Firefox setup).
set -euo pipefail

REPO="saifahmedarfi/KUSHUMPULSE"
REF="${KUSHUM_REF:-main}"

say()  { printf '\033[1;35m🐾 %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m⚠  %s\033[0m\n' "$*" >&2; }
die()  { printf '\033[1;31m✘ %s\033[0m\n' "$*" >&2; exit 1; }

# read answers from the terminal even when the script itself arrives on stdin (curl | bash)
ask() {   # question, default (y/n)
    local reply def="$2"
    if [[ -r /dev/tty ]]; then
        read -r -p "$1 [$( [[ $def == y ]] && echo Y/n || echo y/N )] " reply < /dev/tty || reply=""
    else
        reply=""
    fi
    reply="${reply:-$def}"
    [[ "$reply" =~ ^[Yy] ]]
}

[[ $EUID -ne 0 ]] || die "Run this as your normal user, not root (it installs into your home folder)."
[[ "$(uname -s)" == Linux ]] || die "KushumPulse is for Linux desktops."
command -v tar >/dev/null || die "tar is required."
if command -v curl >/dev/null; then
    fetch() { curl -fsSL --retry 3 "$1" -o "$2"; }
elif command -v wget >/dev/null; then
    fetch() { wget -q --tries=3 "$1" -O "$2"; }
else
    die "curl or wget is required."
fi
command -v systemctl >/dev/null || die "systemd is required (KushumPulse runs as a systemd user service)."

# ------------------------------------------------------------ system packages
have_bindings() {
    /usr/bin/python3 - <<'EOF' 2>/dev/null
import sys, gi
assert sys.version_info >= (3, 10)
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, Gio, GLib
EOF
}

if ! have_bindings || ! command -v glib-compile-schemas >/dev/null; then
    if command -v apt-get >/dev/null; then
        PKGS="python3 python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 libglib2.0-bin"; CMD="sudo apt-get install -y $PKGS"
    elif command -v dnf >/dev/null; then
        PKGS="python3 python3-gobject gtk4 libadwaita glib2"; CMD="sudo dnf install -y $PKGS"
    elif command -v pacman >/dev/null; then
        PKGS="python python-gobject gtk4 libadwaita glib2"; CMD="sudo pacman -S --needed --noconfirm $PKGS"
    elif command -v zypper >/dev/null; then
        PKGS="python3 python3-gobject typelib-1_0-Gtk-4_0 typelib-1_0-Adw-1 glib2-tools"; CMD="sudo zypper install -y $PKGS"
    else
        die "Python GTK 4 + libadwaita bindings are missing. Install PyGObject, GTK 4 and libadwaita, then run this again."
    fi
    say "KushumPulse needs a few system packages: $PKGS"
    if ask "Install them now with: $CMD ?" y; then
        $CMD < /dev/tty
    else
        die "Install them with:  $CMD   and run this again."
    fi
    have_bindings || die "The GTK 4 / libadwaita bindings still aren't usable (Python 3.10+ is required)."
fi

# ------------------------------------------------------------ download + install
TMP="$(mktemp -d "${TMPDIR:-/tmp}/kushumpulse.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
say "Downloading KushumPulse ($REF)"
if [[ -n "${KUSHUM_TARBALL:-}" ]]; then      # testing: a local source tarball instead of GitHub
    cp "$KUSHUM_TARBALL" "$TMP/src.tar.gz"
else
    fetch "https://codeload.github.com/$REPO/tar.gz/$REF" "$TMP/src.tar.gz" || die "Download failed. Check your connection."
fi
mkdir -p "$TMP/src"
tar -xzf "$TMP/src.tar.gz" -C "$TMP/src" --strip-components=1
[[ -x "$TMP/src/install.sh" ]] || die "The download doesn't look like KushumPulse."

KUSHUM_FROM="${KUSHUM_FROM:-}" "$TMP/src/install.sh"
