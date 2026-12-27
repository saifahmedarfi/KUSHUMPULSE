"""Input sanitising helpers. All external text passes through here."""
import re
import unicodedata
from urllib.parse import urlparse

_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")


def clean(text, max_len=10_000, single_line=False):
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    text = unicodedata.normalize("NFC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CTRL.sub("", text)
    if single_line:
        text = re.sub(r"\s+", " ", text)
    else:
        text = re.sub(r"[ \t]+\n", "\n", text)
        text = re.sub(r"\n{4,}", "\n\n\n", text)
    text = text.strip()
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def clean_url(url):
    """Only http(s) URLs are kept; anything else (javascript:, file:, data:) is dropped."""
    url = clean(url, 2000, single_line=True)
    if not url:
        return ""
    try:
        u = urlparse(url)
    except ValueError:
        return ""
    if u.scheme not in ("http", "https") or not u.netloc:
        return ""
    return url


def clean_list(items, max_items=20, max_len=500):
    out, seen = [], set()
    if isinstance(items, str):
        items = [i for i in items.split("\n")]
    for it in items or []:
        s = clean(it, max_len, single_line=True)
        s = re.sub(r"^(?:[-*•▪◦]|\d+[.)]|\[[ xX]\])\s+", "", s).strip()
        key = s.lower()
        if s and key not in seen:
            seen.add(key)
            out.append(s)
        if len(out) >= max_items:
            break
    return out


def platform_from_url(url):
    host = (urlparse(url).hostname or "").lower() if url else ""
    if host.endswith("chatgpt.com") or host.endswith("chat.openai.com"):
        return "chatgpt"
    if host.endswith("claude.ai"):
        return "claude"
    if host.endswith("gemini.google.com") or host.endswith("aistudio.google.com"):
        return "gemini"
    return ""
