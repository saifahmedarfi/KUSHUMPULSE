#!/usr/bin/env bash
# Get a Mozilla-signed copy of the KushumPulse Firefox extension, so it stays installed.
#
# Release Firefox only keeps add-ons signed by Mozilla. "Unlisted" signing is free,
# automatic (usually a few minutes), and private: the add-on is NOT published on
# addons.mozilla.org. Only the extension's own code is uploaded, none of your data.
#
# One-time:
#   1. Sign in at https://addons.mozilla.org (any Firefox account).
#   2. Open https://addons.mozilla.org/developers/addon/api/key/ and click "Generate new credentials".
#   3. Run this script and paste the "JWT issuer" and "JWT secret" when asked
#      (or export AMO_JWT_ISSUER / AMO_JWT_SECRET first).
#
#   tools/sign_firefox.sh            unlisted (private) signing, for yourself
#   tools/sign_firefox.sh --listed   submit to addons.mozilla.org as a free public listing,
#                                    with the listing text from browser-extension/amo-metadata.json.
#                                    Mozilla reviews it (hours to a few days); the script does not wait.
#   tools/sign_firefox.sh --fetch    after approval: download the public signed copy (no keys needed)
# When run from a source checkout, the signed file is also put in
# browser-extension/dist/kushumpulse.xpi, which install.sh ships to new users.
set -euo pipefail

CHANNEL=unlisted
[[ "${1:-}" == "--listed" ]] && CHANNEL=listed
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}/kushum/browser-extension"
GUID="kushumpulse@kushum.local"

save_xpi() {   # put a signed xpi where install.sh and the setup page find it
    install -m 644 "$1" "$DATA/kushumpulse.xpi"
    echo "Signed copy: $DATA/kushumpulse.xpi"
    if [[ -d "$ROOT/browser-extension/src" ]]; then
        mkdir -p "$ROOT/browser-extension/dist"
        install -m 644 "$1" "$ROOT/browser-extension/dist/kushumpulse.xpi"
        echo "Also saved to $ROOT/browser-extension/dist/kushumpulse.xpi (commit it to ship it to new users)."
    fi
}

if [[ "${1:-}" == "--fetch" ]]; then
    INFO="$(curl -fsSL "https://addons.mozilla.org/api/v5/addons/addon/$GUID/")" || {
        echo "Not public yet: Mozilla hasn't approved the listing. Check https://addons.mozilla.org/developers/addons"; exit 1; }
    URL="$(printf '%s' "$INFO" | python3 -c 'import json,sys; print(json.load(sys.stdin)["current_version"]["file"]["url"])')"
    PAGE="$(printf '%s' "$INFO" | python3 -c 'import json,sys; print(json.load(sys.stdin)["url"])')"
    TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
    curl -fsSL -o "$TMP/kushumpulse.xpi" "$URL"
    unzip -l "$TMP/kushumpulse.xpi" | grep -q "META-INF/mozilla.rsa" || { echo "Downloaded file isn't signed; not saving it."; exit 1; }
    save_xpi "$TMP/kushumpulse.xpi"
    echo "Public listing: $PAGE"
    exit 0
fi
SRC="$DATA/firefox"
[[ -f "$SRC/manifest.json" ]] || { echo "Extension not found in $SRC - run install.sh first."; exit 1; }
command -v npx >/dev/null || { echo "Node.js (npx) is required: sudo apt install nodejs npm"; exit 1; }

# Keys are read with stray spaces and line breaks removed (pasting often adds them),
# checked for the right shape, and tried against Mozilla before anything is uploaded.
clean() { printf '%s' "$1" | tr -d '[:space:]'; }
AMO_JWT_ISSUER="$(clean "${AMO_JWT_ISSUER:-}")"
AMO_JWT_SECRET="$(clean "${AMO_JWT_SECRET:-}")"
for _ in 1 2 3; do
    [[ "$AMO_JWT_ISSUER" =~ ^user:[0-9]+:[0-9]+$ ]] && break
    [[ -n "$AMO_JWT_ISSUER" ]] && echo "That doesn't look like a JWT issuer (it should look like user:12345:67)."
    read -r -p "JWT issuer: " AMO_JWT_ISSUER || true
    AMO_JWT_ISSUER="$(clean "$AMO_JWT_ISSUER")"
done
[[ "$AMO_JWT_ISSUER" =~ ^user:[0-9]+:[0-9]+$ ]] || { echo "No valid JWT issuer given."; exit 1; }
for _ in 1 2 3; do
    [[ "$AMO_JWT_SECRET" =~ ^[0-9a-f]{64}$ ]] && break
    [[ -n "$AMO_JWT_SECRET" ]] && echo "That doesn't look like a JWT secret (64 characters, 0-9 and a-f)."
    read -r -s -p "JWT secret (hidden while you paste): " AMO_JWT_SECRET || true
    echo
    AMO_JWT_SECRET="$(clean "$AMO_JWT_SECRET")"
done
[[ "$AMO_JWT_SECRET" =~ ^[0-9a-f]{64}$ ]] || { echo "No valid JWT secret given."; exit 1; }
echo "Checking the keys with addons.mozilla.org…"
AMO_JWT_ISSUER="$AMO_JWT_ISSUER" AMO_JWT_SECRET="$AMO_JWT_SECRET" python3 -I - <<'PYCHECK' || exit 1
import base64, hashlib, hmac, json, os, time, uuid, urllib.request, urllib.error
b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=")
now = int(time.time())
head = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
body = b64(json.dumps({"iss": os.environ["AMO_JWT_ISSUER"], "jti": str(uuid.uuid4()),
                       "iat": now, "exp": now + 60}).encode())
sig = b64(hmac.new(os.environ["AMO_JWT_SECRET"].encode(), head + b"." + body, hashlib.sha256).digest())
req = urllib.request.Request("https://addons.mozilla.org/api/v5/accounts/profile/",
                             headers={"Authorization": "JWT " + (head + b"." + body + b"." + sig).decode()})
try:
    me = json.load(urllib.request.urlopen(req, timeout=30))
    print(f"Keys OK: signed in as {me.get('name') or me.get('username')}.")
except urllib.error.HTTPError as e:
    detail = e.read().decode(errors="replace")
    print(f"Mozilla rejected the keys ({e.code}): {detail}")
    print("Generate fresh ones at https://addons.mozilla.org/developers/addon/api/key/ and try again.")
    raise SystemExit(1)
PYCHECK

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
if [[ "$CHANNEL" == listed ]]; then
    META="$ROOT/browser-extension/amo-metadata.json"
    [[ -f "$META" ]] || META="$(dirname "$SRC")/amo-metadata.json"
    [[ -f "$META" ]] || { echo "Listing text not found (browser-extension/amo-metadata.json)."; exit 1; }
    echo "Submitting KushumPulse to addons.mozilla.org as a free public listing…"
    WEB_EXT_API_KEY="$AMO_JWT_ISSUER" WEB_EXT_API_SECRET="$AMO_JWT_SECRET" \
        npx --yes web-ext@8 sign --channel=listed --source-dir "$SRC" --artifacts-dir "$TMP" \
            --amo-metadata "$META" --approval-timeout 0 --ignore-files "*.map"
    echo
    echo "Submitted. Mozilla reviews new listings by hand; this usually takes a few hours to a few days."
    echo "Follow it at https://addons.mozilla.org/developers/addons (you'll also get an email)."
    echo "While waiting, add screenshots there (Edit Product Page → Images); docs/shots/*.png are ready to use."
    echo "Once approved, run: $0 --fetch"
    exit 0
fi
echo "Submitting to Mozilla for private (unlisted) signing; this takes a few minutes…"
WEB_EXT_API_KEY="$AMO_JWT_ISSUER" WEB_EXT_API_SECRET="$AMO_JWT_SECRET" \
    npx --yes web-ext@8 sign --channel=unlisted --source-dir "$SRC" --artifacts-dir "$TMP" \
        --approval-timeout 900000 --ignore-files "*.map"
XPI="$(ls "$TMP"/*.xpi | head -1)"
save_xpi "$XPI"
DL="$(xdg-user-dir DOWNLOAD 2>/dev/null || echo "$HOME/Downloads")"
mkdir -p "$DL" && install -m 644 "$XPI" "$DL/kushumpulse.xpi"
echo "Opening the install link in Firefox. Allow the install, then click “Add”."
xdg-open "http://127.0.0.1:47321/kushumpulse.xpi" >/dev/null 2>&1 || \
    echo "Open http://127.0.0.1:47321/setup in Firefox and click “Install KushumPulse”."
