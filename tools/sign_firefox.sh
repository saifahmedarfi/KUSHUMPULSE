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
set -euo pipefail

DATA="${XDG_DATA_HOME:-$HOME/.local/share}/kushum/browser-extension"
SRC="$DATA/firefox"
[[ -f "$SRC/manifest.json" ]] || { echo "Extension not found in $SRC - run install.sh first."; exit 1; }
command -v npx >/dev/null || { echo "Node.js (npx) is required: sudo apt install nodejs npm"; exit 1; }

if [[ -z "${AMO_JWT_ISSUER:-}" ]]; then
    read -r -p "JWT issuer (looks like user:12345:67): " AMO_JWT_ISSUER
fi
if [[ -z "${AMO_JWT_SECRET:-}" ]]; then
    read -r -s -p "JWT secret: " AMO_JWT_SECRET
    echo
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
echo "Submitting to Mozilla for (unlisted, private) signing. This can take a few minutes…"
WEB_EXT_API_KEY="$AMO_JWT_ISSUER" WEB_EXT_API_SECRET="$AMO_JWT_SECRET" \
    npx --yes web-ext@8 sign --channel=unlisted --source-dir "$SRC" --artifacts-dir "$TMP" \
        --approval-timeout 900000 --ignore-files "*.map"
XPI="$(ls "$TMP"/*.xpi | head -1)"
install -m 644 "$XPI" "$DATA/kushumpulse.xpi"
DL="$(xdg-user-dir DOWNLOAD 2>/dev/null || echo "$HOME/Downloads")"
mkdir -p "$DL" && install -m 644 "$XPI" "$DL/kushumpulse.xpi"
echo "Signed: $DATA/kushumpulse.xpi (copy in $DL/kushumpulse.xpi)"
echo "Opening the install link in Firefox. Allow the install, then click “Add”."
xdg-open "http://127.0.0.1:47321/kushumpulse.xpi" >/dev/null 2>&1 || \
    echo "Open http://127.0.0.1:47321/setup in Firefox and click “Install KushumPulse”."
