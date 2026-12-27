"""Import conversations from exported files (no network, no credentials).

Supported:
* ChatGPT data export  - conversations.json (or the .zip containing it)
* Claude data export   - conversations.json (or the .zip)
* Gemini (Google Takeout "My Activity > Gemini Apps") - MyActivity.json / .html
* Plain text / Markdown transcripts ("User:" / "Assistant:" markers optional)

Each importer returns a list of {id, title, platform, url, created, messages}.
"""
import html
import json
import re
import zipfile
from datetime import datetime
from pathlib import Path

from .parse import split_transcript
from .textutil import clean

MAX_FILE = 300 * 1024 * 1024


class ImportError_(Exception):
    pass


def _ts(v):
    try:
        if isinstance(v, (int, float)):
            return int(v)
        if isinstance(v, str) and v:
            return int(datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp())
    except (ValueError, OSError):
        pass
    return None


def _chatgpt_text(content):
    if not isinstance(content, dict):
        return ""
    parts = content.get("parts")
    if isinstance(parts, list):
        return "\n".join(p for p in parts if isinstance(p, str))
    if isinstance(content.get("text"), str):
        return content["text"]
    return ""


def parse_chatgpt(data):
    convs = []
    for c in data:
        if not isinstance(c, dict) or "mapping" not in c:
            continue
        mapping = c.get("mapping") or {}
        node = c.get("current_node")
        chain = []
        seen = set()
        while node and node in mapping and node not in seen:
            seen.add(node)
            chain.append(mapping[node])
            node = mapping[node].get("parent")
        chain.reverse()
        if not chain:  # fall back to insertion order
            chain = list(mapping.values())
        msgs = []
        for n in chain:
            m = n.get("message") or {}
            role = (m.get("author") or {}).get("role")
            if role not in ("user", "assistant"):
                continue
            if (m.get("metadata") or {}).get("is_visually_hidden_from_conversation"):
                continue
            text = _chatgpt_text(m.get("content"))
            if text.strip():
                msgs.append({"role": role, "text": text})
        cid = c.get("conversation_id") or c.get("id") or ""
        convs.append({"id": str(cid), "title": c.get("title") or "Untitled", "platform": "chatgpt",
                      "url": f"https://chatgpt.com/c/{cid}" if cid else "", "created": _ts(c.get("create_time")),
                      "messages": msgs})
    return convs


def parse_claude(data):
    convs = []
    for c in data:
        if not isinstance(c, dict) or "chat_messages" not in c:
            continue
        msgs = []
        for m in c.get("chat_messages") or []:
            role = "user" if m.get("sender") == "human" else "assistant"
            text = m.get("text") or ""
            if not text and isinstance(m.get("content"), list):
                text = "\n".join(p.get("text", "") for p in m["content"] if isinstance(p, dict) and p.get("type") == "text")
            if text.strip():
                msgs.append({"role": role, "text": text})
        uid = c.get("uuid") or ""
        convs.append({"id": str(uid), "title": c.get("name") or "Untitled", "platform": "claude",
                      "url": f"https://claude.ai/chat/{uid}" if uid else "", "created": _ts(c.get("created_at")),
                      "messages": msgs})
    return convs


def _strip_html(s):
    s = re.sub(r"(?is)<(script|style).*?</\1>", "", s)
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h\d>", "\n", s)
    s = re.sub(r"(?i)<li[^>]*>", "- ", s)
    s = re.sub(r"<[^>]+>", "", s)
    return html.unescape(s)


def parse_gemini_activity(data):
    """Takeout MyActivity.json: each entry is one prompt + (html) response."""
    convs = []
    for i, e in enumerate(data):
        if not isinstance(e, dict):
            continue
        title = e.get("title") or ""
        prompt = re.sub(r"^(Prompted|Asked)\s+", "", title).strip()
        resp = ""
        for k in ("safeHtmlItem", "subtitles"):
            v = e.get(k)
            if isinstance(v, list):
                resp += "\n".join(_strip_html(x.get("html", "") or x.get("name", "")) for x in v if isinstance(x, dict))
        msgs = []
        if prompt:
            msgs.append({"role": "user", "text": prompt})
        if resp.strip():
            msgs.append({"role": "assistant", "text": resp})
        if msgs:
            convs.append({"id": str(i), "title": (prompt[:70] or "Gemini prompt"), "platform": "gemini", "url": "",
                          "created": _ts(e.get("time")), "messages": msgs})
    return convs


def parse_gemini_html(text):
    cells = re.split(r'(?i)<div class="outer-cell', text)
    convs = []
    for i, cell in enumerate(cells[1:]):
        plain = _strip_html(cell)
        lines = [ln.strip() for ln in plain.split("\n") if ln.strip()]
        lines = [ln for ln in lines if ln not in ("Gemini Apps", "Products:", "Gemini Apps Activity")]
        if not lines:
            continue
        prompt = re.sub(r"^(Prompted|Asked)\s+", "", lines[0])
        resp = "\n".join(lines[2:])  # skip timestamp line
        convs.append({"id": str(i), "title": prompt[:70], "platform": "gemini", "url": "", "created": None,
                      "messages": [{"role": "user", "text": prompt}, {"role": "assistant", "text": resp}]})
    return convs


def _load_json_any(raw):
    try:
        return json.loads(raw)
    except ValueError as e:
        raise ImportError_(f"Not valid JSON: {e}") from e


def _from_json(data, hint=""):
    if isinstance(data, dict):
        for k in ("conversations", "items", "data"):
            if isinstance(data.get(k), list):
                data = data[k]
                break
        else:
            data = [data]
    if not isinstance(data, list) or not data:
        raise ImportError_("No conversations found in file")
    first = next((d for d in data if isinstance(d, dict)), {})
    if "mapping" in first:
        return parse_chatgpt(data)
    if "chat_messages" in first:
        return parse_claude(data)
    if "header" in first or "safeHtmlItem" in first or "Gemini" in str(first.get("header", "")):
        return parse_gemini_activity(data)
    raise ImportError_("Unrecognised JSON export format")


def load_file(path):
    p = Path(path)
    if not p.is_file():
        raise ImportError_("File not found")
    if p.stat().st_size > MAX_FILE:
        raise ImportError_("File is too large (max 300 MB)")
    suffix = p.suffix.lower()
    if suffix == ".zip":
        with zipfile.ZipFile(p) as z:
            names = z.namelist()
            pick = next((n for n in names if n.endswith("conversations.json")), None) or \
                next((n for n in names if n.lower().endswith("myactivity.json")), None) or \
                next((n for n in names if n.lower().endswith("myactivity.html")), None)
            if not pick:
                raise ImportError_("No conversations.json / MyActivity file in the archive")
            info = z.getinfo(pick)
            if info.file_size > MAX_FILE:
                raise ImportError_("Archived file too large")
            raw = z.read(pick).decode("utf-8", "replace")
            if pick.lower().endswith(".html"):
                return parse_gemini_html(raw)
            return _from_json(_load_json_any(raw))
    raw = p.read_text(encoding="utf-8", errors="replace")
    if suffix == ".json":
        return _from_json(_load_json_any(raw))
    if suffix in (".html", ".htm"):
        if "outer-cell" in raw:
            return parse_gemini_html(raw)
        raw = _strip_html(raw)
    msgs = split_transcript(raw)
    title = p.stem.replace("_", " ").replace("-", " ")
    for ln in raw.split("\n"):
        if ln.startswith("# "):
            title = ln[2:].strip()
            break
    return [{"id": "0", "title": clean(title, 120, True), "platform": "file", "url": "", "created": None,
             "messages": msgs}]
