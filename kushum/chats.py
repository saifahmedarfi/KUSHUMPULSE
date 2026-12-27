"""AI conversations (ChatGPT / Claude / Gemini) discovered automatically.

Two sources feed the same `conversations` table:
  * Firefox history (titles + links + visit times, no setup needed), see firefox.py
  * the Firefox extension's auto-sync (full conversation text while you use the site)

A conversation is either in the inbox, linked to a project (visits/updates count as
work on that project), ignored, or old (seen before KushumPulse was installed).
"""
import hashlib
import json
import re

from .parse import GENERIC_TITLES, structure, transcript_text
from .textutil import clean

URL_PATTERNS = [
    ("chatgpt", re.compile(r"^https://(?:chatgpt\.com|chat\.openai\.com)/(?:g/[^/?#]+/)?c/([0-9a-zA-Z-]{8,})")),
    ("claude", re.compile(r"^https://claude\.ai/chat/([0-9a-fA-F-]{8,})")),
    ("gemini", re.compile(r"^https://gemini\.google\.com/(?:u/\d+/)?(?:app|gem/[^/?#]+)/([0-9a-fA-F]{6,})")),
]
PLATFORM_LABEL = {"chatgpt": "ChatGPT", "claude": "Claude", "gemini": "Gemini"}
PROJECT_SCORE_MIN = 2       # content score from which a chat "looks like a project"
RETURN_DAYS_MIN = 3         # ...or you came back to it on this many different days


def identify(url):
    """-> (platform, conv_key, clean_url) for a conversation URL, else None."""
    if not isinstance(url, str):
        return None
    for platform, rx in URL_PATTERNS:
        m = rx.match(url.strip())
        if m:
            cid = m.group(1).lower()
            return platform, f"{platform}:{cid}", m.group(0)
    return None


_SUFFIX = re.compile(r"\s*[-|–—]\s*(ChatGPT|Claude|Gemini|Google Gemini)\s*$", re.I)
_PREFIX = re.compile(r"^\s*(ChatGPT|Claude|Gemini)\s*[-|–—:]\s*", re.I)


def clean_title(title):
    t = clean(title or "", 200, True)
    t = _PREFIX.sub("", _SUFFIX.sub("", t)).strip()
    return "" if t.lower() in GENERIC_TITLES else t


def display_title(conv, limit=70):
    """The chat's title, or a readable stand-in when Firefox only recorded "ChatGPT"/"Gemini".

    Some sites use the first message as the title, so long ones are cut at a word boundary."""
    title = (conv.get("title") or "").strip()
    if title:
        if len(title) > limit:
            cut = title[:limit].rsplit(" ", 1)[0].rstrip(" ,.:;-–")
            title = (cut or title[:limit]) + "…"
        return title
    from datetime import datetime
    when = datetime.fromtimestamp(conv.get("first_seen") or conv.get("last_visit") or 0).strftime("%-d %b")
    return f"{PLATFORM_LABEL.get(conv.get('platform'), 'AI')} chat from {when}"


def content_hash(messages):
    return hashlib.sha1(json.dumps(messages, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def project_score(draft):
    """How much a structured draft looks like a real plan (0..7)."""
    keys = ("objectives", "research_questions", "methodology", "tech_requirements", "next_tasks", "progress")
    score = sum(1 for k in keys if draft.get(k))
    if len(draft.get("next_tasks") or []) >= 3:
        score += 1
    if (draft.get("message_count") or 0) < 2:
        score = min(score, 1)
    return score


def looks_like_project(conv):
    return (conv.get("project_score") or 0) >= PROJECT_SCORE_MIN or (conv.get("visit_days") or 0) >= RETURN_DAYS_MIN


def draft_for(conv):
    """An editable project draft for a conversation (from its synced text if we have it)."""
    msgs = json.loads(conv["messages"]) if conv.get("messages") else []
    if msgs:
        d = structure(msgs, conv.get("title") or "", conv["url"], conv["platform"])
    else:
        d = {"name": conv.get("title") or f"{PLATFORM_LABEL.get(conv['platform'], 'AI')} conversation",
             "description": "", "next_tasks": [], "conversation_url": conv["url"], "message_count": 0}
    if conv.get("title") or not msgs:
        d["name"] = display_title(conv)
    d["conversation_url"] = conv["url"]
    d["source_platform"] = conv["platform"]
    d["_raw"] = {"messages": msgs, "platform": conv["platform"], "url": conv["url"], "title": conv.get("title") or ""}
    d["_conversation_id"] = conv["id"]
    return d


def list_text(items):
    return "\n".join(f"- {x}" for x in items or [])


def create_project_from(store, conv, status="planned"):
    """One-click: turn a conversation into a project (used by the cat and the extension)."""
    d = draft_for(conv)
    fields = {
        "description": d.get("description", ""), "category": d.get("category") or "General",
        "status": status, "source_platform": conv["platform"], "conversation_url": conv["url"],
        "next_action": d.get("next_action", ""),
    }
    for k in ("objectives", "research_questions", "methodology", "tech_requirements", "progress", "open_questions"):
        if d.get(k):
            fields[k] = list_text(d[k])
    pid = store.create_project(d["name"][:200] or "Untitled project", **fields)
    for t in d.get("next_tasks") or []:
        try:
            store.add_task(pid, t)
        except ValueError:
            pass
    msgs = d["_raw"]["messages"]
    if msgs:
        store.add_capture(pid, conv["platform"], conv["url"], display_title(conv), transcript_text(msgs))
    store.link_conversation(conv["id"], pid)
    return pid
