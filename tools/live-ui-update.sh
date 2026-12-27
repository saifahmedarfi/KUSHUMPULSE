#!/usr/bin/env bash
# Push KushumPulse UI changes into the running GNOME session, without logging
# out and without restarting GNOME Shell.
#
#   tools/live-ui-update.sh            detect changes, rebuild, install, refresh
#   tools/live-ui-update.sh --check    only report what changed
#   tools/live-ui-update.sh --force    treat every component as changed
#   tools/live-ui-update.sh --payload  print the one-time Looking Glass snippet
#
# What gets refreshed, and how:
#   character art / animation script -> sprites regenerated (tools/make_character.py)
#   extension code, CSS, sprites      -> live reload of the shell extension: the
#                                        installed extension.js is one bundled file,
#                                        re-imported under a fresh URL and swapped
#                                        in (the gnome-wayland-reload technique).
#                                        Needs one Looking Glass paste the first time,
#                                        after that it is a D-Bus call.
#   backend (kushum/*.py)             -> only the kushum-pulse user service restarts
#   dashboard (kushum/ui)             -> only an open dashboard window is reopened
#   Firefox add-on                    -> rebuilt; needs signing to install
#
# Never touches gnome-shell itself or any process it did not start. Safe to run
# repeatedly: with nothing changed it does nothing.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
UUID="kushum@kushum.github.io"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
APP="$DATA/kushum/app"
EXT_DIR="$DATA/gnome-shell/extensions/$UUID"
STATE="$DATA/kushum/live-ui-state"
UNIT="kushum-pulse.service"
PY=/usr/bin/python3
MODE=update
case "${1:-}" in
    --check) MODE=check ;;
    --force) MODE=force ;;
    --payload) MODE=payload ;;
    -h|--help) sed -n 2,26p "$0"; exit 0 ;;
    "") ;;
    *) echo "unknown option $1 (see --help)" >&2; exit 2 ;;
esac

say()  { printf '\033[1;35m🐾 %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m⚠  %s\033[0m\n' "$*" >&2; }

# ------------------------------------------------------------ the payload
token() { printf 'lg%s%04d' "$(date +%s)" "$((RANDOM % 10000))"; }

# Mirrors liveReload() in extension.js, for a shell still running a version
# that predates the Reload D-Bus method. Looking Glass runs its input as an
# async function (so await works), split on ';' with the last piece returned,
# hence the plain expression at the end. It re-imports the installed extension.js under a unique URL,
# swaps it in, and puts the previous version back if the new one fails.
payload() {
    local t="$1"
    cat <<EOF
const uuid = '$UUID', token = '$t', m = Main.extensionManager, e = m.lookup(uuid);
const {ExtensionState: S} = await import('resource:///org/gnome/shell/misc/extensionUtils.js');
const mod = await import(\`\${e.dir.get_child('extension.js').get_uri()}?reload=\${token}\`);
const next = new mod.default({...e.metadata, dir: e.dir, path: e.path});
const prev = e.stateObj, order = [...m._extensionOrder];
await m._callExtensionDisable(uuid);
e.stateObj = next;
await m._callExtensionEnable(uuid);
let result = \`KushumPulse reloaded (\${token})\`;
if (e.state !== S.ACTIVE) { const why = e.error; e.stateObj = prev; e.state = S.INACTIVE; e.error = ''; await m._callExtensionEnable(uuid); console.error(\`[kushum] live reload \${token} failed: \${why}; previous version restored\`); result = \`failed: \${why}\`; } else { m._extensionOrder.splice(0, m._extensionOrder.length, ...order); console.log(\`[kushum] live reload \${token} ok\`); }
result
EOF
}

# Looking Glass has a one-line entry: send the snippet as a single line
oneline() { tr '\n' ' '; echo; }

if [[ $MODE == payload ]]; then
    payload "$(token)" | oneline
    exit 0
fi

# ------------------------------------------------------------ change detection
hash_of() {   # files under the given paths (relative to ROOT), content hashed
    (cd "$ROOT" && find "$@" -type f ! -name '*.pyc' ! -path '*/__pycache__/*' 2>/dev/null | LC_ALL=C sort \
        | xargs -r sha1sum | sha1sum | cut -c1-16)
}
declare -A NOW
NOW[character]=$(hash_of assets/character assets/animations/sequences.json tools/make_character.py tools/make_sprites.py)
NOW[extension]=$(hash_of gnome-extension tools/bundle_extension.py)
NOW[backend]=$(cd "$ROOT" && find kushum -name '*.py' ! -path 'kushum/ui/*' ! -path '*/__pycache__/*' | LC_ALL=C sort \
    | xargs sha1sum | sha1sum | cut -c1-16)
NOW[dashboard]=$(hash_of kushum/ui)
NOW[firefox]=$(hash_of browser-extension/src tools/build_browser_ext.py)

declare -A OLD
if [[ -f "$STATE" ]]; then
    while IFS='=' read -r k v; do [[ -n "$k" ]] && OLD[$k]=$v; done < "$STATE"
fi
changed() { [[ $MODE == force || "${OLD[$1]:-}" != "${NOW[$1]}" ]]; }

# sprites must also be rebuilt if they are missing or older than their inputs
SPRITES_STALE=0
if [[ ! -f "$ROOT/assets/sprites/animations.json" ]] || \
   [[ -n "$(find "$ROOT/assets/character" "$ROOT/assets/animations/sequences.json" "$ROOT/tools/make_character.py" \
            -newer "$ROOT/assets/sprites/animations.json" -type f 2>/dev/null | head -1)" ]]; then
    SPRITES_STALE=1
fi

LIST=()
for k in character extension backend dashboard firefox; do changed "$k" && LIST+=("$k"); done
[[ $SPRITES_STALE -eq 1 && " ${LIST[*]} " != *" character "* ]] && LIST+=(character)
INSTALLED_VERSION_OK=1
[[ -f "$EXT_DIR/extension.js" ]] || INSTALLED_VERSION_OK=0

if [[ $MODE == check ]]; then
    if [[ ${#LIST[@]} -eq 0 ]]; then say "Nothing changed since the last live update"; else say "Changed: ${LIST[*]}"; fi
    exit 0
fi
if [[ ${#LIST[@]} -eq 0 && $INSTALLED_VERSION_OK -eq 1 ]]; then
    say "Nothing changed since the last live update"
    exit 0
fi
say "Changed: ${LIST[*]:-(first install)}"
has() { [[ " ${LIST[*]} " == *" $1 "* ]]; }

# ------------------------------------------------------------ rebuild
if has character; then
    say "Regenerating Kushum's sprites"
    $PY "$ROOT/tools/make_character.py" build --no-previews | tail -2
    NOW[character]=$(hash_of assets/character assets/animations/sequences.json tools/make_character.py tools/make_sprites.py)
fi

# ------------------------------------------------------------ install
say "Installing files"
if has backend; then
    "$ROOT/install.sh" > "$DATA/kushum/live-ui-install.log" 2>&1
else
    "$ROOT/install.sh" --keep-backend > "$DATA/kushum/live-ui-install.log" 2>&1
fi || { warn "install.sh failed; see $DATA/kushum/live-ui-install.log"; exit 1; }
has backend && say "Backend restarted ($(systemctl --user is-active "$UNIT"))"

# ------------------------------------------------------------ shell extension
shell_has_reload() {
    gdbus introspect --session --dest org.gnome.Shell --object-path /io/github/kushum/Companion 2>/dev/null \
        | grep -q 'Reload'
}
wait_for_marker() {   # token, seconds
    local t="$1" n="$2" since="$3" line
    for _ in $(seq 1 "$n"); do
        line="$(journalctl -b --since "@$since" -o cat 2>/dev/null | grep -F "[kushum] live reload $t" | tail -1 || true)"
        if [[ -n "$line" ]]; then echo "$line"; return 0; fi
        sleep 1
    done
    return 1
}

if has extension || has character || [[ $INSTALLED_VERSION_OK -eq 0 ]]; then
    if ! gnome-extensions info "$UUID" 2>/dev/null | grep -q 'State: ACTIVE'; then
        warn "The extension is not active in this session; it will load at next login."
    elif shell_has_reload; then
        since=$(date +%s)
        t=$(gdbus call --session --dest org.gnome.Shell --object-path /io/github/kushum/Companion \
              --method io.github.kushum.Companion1.Reload | grep -o "'[^']*'" | tr -d "'")
        if r=$(wait_for_marker "$t" 15 "$since"); then
            if [[ "$r" == *" ok"* ]]; then say "Shell extension reloaded live ($t)"; else warn "$r"; exit 1; fi
            # self-check: can Kushum's animations run in this session (also with GNOME's Animations off)?
            st=$(gdbus call --session --dest org.gnome.Shell --object-path /io/github/kushum/Companion \
                   --method io.github.kushum.Companion1.Status 2>/dev/null | sed "s/^('//; s/',)$//")
            if [[ "$st" == *'"easingMs":0'* ]]; then
                warn "Kushum's animations are frozen in this session (status: $st)"; exit 1
            elif [[ -n "$st" ]]; then
                say "Animation self-check passed: $st"
            fi
        else
            warn "No confirmation in the journal yet for reload $t; check: journalctl -b -g 'live reload'"
        fi
    else
        # first time: the running copy predates the Reload method
        t=$(token)
        payload "$t" | oneline > "$DATA/kushum/live-reload-payload.js"
        copied=0
        if [[ -t 0 ]] && command -v wl-copy >/dev/null && wl-copy < "$DATA/kushum/live-reload-payload.js"; then copied=1; fi
        echo
        say "One-time step: the running cat predates live reload. In GNOME:"
        echo "     1. press Alt+F2, type  lg  and press Enter (Looking Glass opens)"
        echo "     2. in the Evaluator line paste $([[ $copied -eq 1 ]] && echo 'the snippet (it is on your clipboard)' || echo "the contents of $DATA/kushum/live-reload-payload.js")"
        echo "     3. press Enter, then Esc to close Looking Glass"
        echo "   It swaps in the new version without restarting GNOME Shell; future updates need no paste."
        if [[ -t 0 ]]; then
            echo "   Waiting up to 3 minutes for it…"
            since=$(( $(date +%s) - 5 ))
            if r=$(wait_for_marker "$t" 180 "$since"); then
                [[ "$r" == *" ok"* ]] && say "Shell extension reloaded live ($t)" || { warn "$r"; exit 1; }
            else
                warn "Not seen yet. Run this script again after pasting to verify."
                exit 0     # state not saved, so the next run tries again
            fi
        else
            exit 0
        fi
    fi
fi

# ------------------------------------------------------------ dashboard
if has dashboard; then
    pids=$(pgrep -u "$(id -u)" -f -- "-m kushum.ui.dashboard" || true)
    if [[ -n "$pids" ]]; then
        for p in $pids; do
            # only our own installed dashboard, never other python processes
            tr '\0' ' ' < "/proc/$p/cmdline" 2>/dev/null | grep -q -- "-m kushum.ui.dashboard" && kill "$p" 2>/dev/null || true
        done
        sleep 1
        setsid "$HOME/.local/bin/kushum-dashboard" >/dev/null 2>&1 < /dev/null &
        say "Dashboard reopened"
    else
        say "Dashboard updated (opens with the new look next time)"
    fi
fi

has firefox && warn "Firefox add-on rebuilt; to install it, sign it: $APP/tools/sign_firefox.sh"

# ------------------------------------------------------------ remember
mkdir -p "$(dirname "$STATE")"
: > "$STATE.tmp"
for k in character extension backend dashboard firefox; do echo "$k=${NOW[$k]}" >> "$STATE.tmp"; done
mv "$STATE.tmp" "$STATE"
say "Live update done"
