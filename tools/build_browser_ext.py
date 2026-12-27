#!/usr/bin/env python3
"""Build the KushumPulse Firefox extension (Manifest V3) from browser-extension/src.

Output:
  browser-extension/build/firefox/            unpacked (about:debugging → Load Temporary Add-on)
  browser-extension/build/kushumpulse-firefox.zip   upload for signing (addons.mozilla.org, unlisted)
"""
import json
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "browser-extension" / "src"
OUT = ROOT / "browser-extension" / "build"
VERSION = "1.4.0"
SIZES = (16, 32, 48, 96, 128)
AI_MATCHES = ["*://chatgpt.com/*", "*://chat.openai.com/*", "*://claude.ai/*", "*://gemini.google.com/*"]

MANIFEST = {
    "manifest_version": 3,
    "name": "KushumPulse",
    "short_name": "KushumPulse",
    "version": VERSION,
    "description": "Syncs your ChatGPT, Claude and Gemini conversations to KushumPulse, your local project companion, "
                   "and lets you save ideas. Data stays on your computer.",
    "permissions": ["activeTab", "scripting", "contextMenus", "storage"],
    "host_permissions": AI_MATCHES + ["http://127.0.0.1/*"],
    "background": {"scripts": ["background.js"]},
    "content_scripts": [{"matches": AI_MATCHES, "js": ["autosync.js"], "run_at": "document_idle"}],
    "action": {"default_title": "KushumPulse: ideas & chat sync", "default_popup": "popup.html",
               "default_icon": {str(s): f"icons/icon-{s}.png" for s in SIZES}},
    "icons": {str(s): f"icons/icon-{s}.png" for s in SIZES},
    "options_ui": {"page": "options.html"},
    "commands": {"_execute_action": {"suggested_key": {"default": "Alt+Shift+K"},
                                      "description": "Open KushumPulse (quick idea, chat status)"}},
    "content_security_policy": {"extension_pages": "script-src 'self'; object-src 'none'"},
    "browser_specific_settings": {"gecko": {
        "id": "kushumpulse@kushum.local",
        "strict_min_version": "140.0",
        "data_collection_permissions": {"required": ["websiteContent", "browsingActivity"]},
    }},
}


def icons(dest):
    from PIL import Image
    src = ROOT / "assets" / "sprites" / "icon.png"
    (dest / "icons").mkdir(parents=True, exist_ok=True)
    im = Image.open(src).convert("RGBA")
    for s in SIZES:
        im.resize((s, s), Image.LANCZOS).save(dest / "icons" / f"icon-{s}.png", optimize=True)


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    dest = OUT / "firefox"
    dest.mkdir(parents=True)
    for f in SRC.iterdir():
        if f.is_file() and f.name != "autosync.body.js":
            shutil.copy2(f, dest / f.name)
    extract = (ROOT / "kushum" / "web" / "extract.js").read_text().strip().rstrip(";")
    shutil.copy2(ROOT / "kushum" / "web" / "extract.js", dest / "extract.js")
    body = (SRC / "autosync.body.js").read_text()
    (dest / "autosync.js").write_text(f"const __kushumExtract = () => {extract};\n\n{body}")
    icons(dest)
    (dest / "manifest.json").write_text(json.dumps(MANIFEST, indent=2) + "\n")
    z = OUT / "kushumpulse-firefox.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(dest.rglob("*")):
            if f.is_file():
                zf.write(f, f.relative_to(dest))
    print("built", dest)
    print("built", z)
    return 0


if __name__ == "__main__":
    sys.exit(main())
