#!/usr/bin/env bash
# Isolated headless GNOME Shell for testing the companion without touching
# the real session: private D-Bus, private dconf/XDG dirs, virtual monitor.
#
#   tools/devshell.sh start [WxH]   start bus + backend + headless shell
#   tools/devshell.sh env           print exports for the test session
#   tools/devshell.sh dev OP_JSON   call the extension's dev hook
#   tools/devshell.sh shot FILE     screenshot of the virtual monitor
#   tools/devshell.sh stop
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
T="${KUSHUM_DEVSHELL_DIR:-${TMPDIR:-/tmp}/kushum-devshell}"
UUID="kushum@kushum.github.io"

envfile() { echo "$T/env.sh"; }

case "${1:-}" in
start)
  SIZE="${2:-1920x1200}"
  "$0" stop >/dev/null 2>&1 || true
  rm -rf "$T"; mkdir -p "$T"/{config,cache,data,state,runtime,kdata,kconfig}
  chmod 700 "$T/runtime"
  EXT="$T/data/gnome-shell/extensions/$UUID"
  mkdir -p "$EXT"
  python3 "$ROOT/tools/bundle_extension.py" "$ROOT/gnome-extension/$UUID" "$EXT" >/dev/null
  mkdir -p "$EXT/sprites"; cp "$ROOT"/assets/sprites/*.png "$ROOT"/assets/sprites/*.json "$EXT/sprites/"
  glib-compile-schemas "$EXT/schemas"
  cat > "$(envfile)" <<EOF
export XDG_CONFIG_HOME="$T/config" XDG_CACHE_HOME="$T/cache" XDG_DATA_HOME="$T/data" XDG_RUNTIME_DIR="$T/runtime" XDG_STATE_HOME="$T/state"
export KUSHUM_DATA_DIR="$T/kdata" KUSHUM_CONFIG_DIR="$T/kconfig" KUSHUM_STATE_DIR="$T/state/kushum"
export KUSHUM_DEV=1 PYTHONPATH="$ROOT"
unset WAYLAND_DISPLAY DISPLAY
EOF
  # shellcheck disable=SC1090
  source "$(envfile)"
  ADDR=$(dbus-daemon --session --fork --print-address=1 --print-pid=3 3>"$T/bus.pid")
  echo "export DBUS_SESSION_BUS_ADDRESS='$ADDR'" >> "$(envfile)"
  export DBUS_SESSION_BUS_ADDRESS="$ADDR"
  gsettings set org.gnome.shell enabled-extensions "['$UUID']"
  gsettings set org.gnome.shell welcome-dialog-last-shown-version '999'
  # KUSHUM_DEVSHELL_ANIMATIONS=false mimics a desktop with GNOME's Animations switch off
  gsettings set org.gnome.desktop.interface enable-animations "${KUSHUM_DEVSHELL_ANIMATIONS:-true}"
  echo '{"capture":{"port":47398},"quiet_hours":{"enabled":false},"night":{"enabled":false},"user_name":"Saif"}' > "$KUSHUM_CONFIG_DIR/settings.json"
  setsid nohup python3 -m kushum.cli service > "$T/backend.log" 2>&1 < /dev/null &
  echo $! > "$T/backend.pid"
  sleep 1
  setsid nohup gnome-shell --headless --wayland --no-x11 --wayland-display=kushum-test \
      --virtual-monitor "$SIZE" > "$T/shell.log" 2>&1 < /dev/null &
  echo $! > "$T/shell.pid"
  for i in $(seq 1 200); do
    if gdbus call --session --dest org.gnome.Shell --object-path /io/github/kushum/CompanionDev \
        --method io.github.kushum.CompanionDev.Do '{"op":"info"}' >/dev/null 2>&1; then
      echo "devshell ready ($T)"; exit 0
    fi
    sleep 0.5
  done
  echo "shell did not expose dev hooks; see $T/shell.log"; exit 1
  ;;
env) cat "$(envfile)" ;;
dev)
  source "$(envfile)"
  gdbus call --session --dest org.gnome.Shell --object-path /io/github/kushum/CompanionDev \
      --method io.github.kushum.CompanionDev.Do "$2"
  ;;
shot)
  source "$(envfile)"
  gdbus call --session --dest org.gnome.Shell --object-path /io/github/kushum/CompanionDev \
      --method io.github.kushum.CompanionDev.Screenshot "$2" >/dev/null
  sleep 0.8
  ;;
backend)
  source "$(envfile)"
  shift
  gdbus call --session --dest io.github.kushum.Pulse --object-path /io/github/kushum/Pulse \
      --method io.github.kushum.Pulse1.Action "$1" "${2:-{\}}"
  ;;
stop)
  for p in shell backend bus; do
    [ -f "$T/$p.pid" ] && kill "$(cat "$T/$p.pid")" 2>/dev/null || true
  done
  sleep 1
  echo stopped
  ;;
*) sed -n 2,12p "$0" ;;
esac
