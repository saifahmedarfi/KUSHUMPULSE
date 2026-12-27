"""Turn an AI conversation into a structured project draft - locally, no API.

Heuristics: markdown-ish section headings in the conversation are mapped to
project fields (objectives, methodology, ...), checklists become tasks, and
question lines become research / open questions. Later messages win for
"current progress" and "next steps". Everything is editable in the preview.
"""
import re

from .textutil import clean, clean_list, clean_url, platform_from_url

FIELDS = ("objectives", "research_questions", "methodology", "tech_requirements",
          "progress", "open_questions", "next_tasks", "overview")

HEADING_MAP = [
    ("research_questions", r"research questions?|\bRQs?\b|key questions|questions to (answer|investigate)|hypothes[ie]s"),
    ("open_questions", r"open questions|unresolved|unknowns?|risks?|challenges|limitations|concerns|to clarify|blockers?|caveats"),
    ("next_tasks", r"next steps?|action items?|to-?dos?|tasks?|roadmap|immediate actions?|what to do next|plan of action|"
                   r"milestones?|phases?|timeline|week \d|step[- ]by[- ]step|getting started|deliverables"),
    ("progress", r"progress|status|done so far|completed|what we have|current state|achievements|so far"),
    ("methodology", r"methodolog|approach|methods?\b|experimental (design|setup)|pipeline|architecture|design|"
                    r"evaluation|experiments?|strategy|framework|how it works|workflow|implementation plan"),
    ("tech_requirements", r"tech(nical)? (stack|requirements)|requirements|dependencies|stack|tools|"
                          r"technologies|prerequisites|hardware|software|datasets?|resources|libraries|infrastructure"),
    ("objectives", r"objectives?|goals?|aims?|purpose|motivation|contributions?|vision|mission|success criteria|outcomes?"),
    ("overview", r"overview|summary|abstract|tl;?dr|introduction|idea|concept|description|the project|problem statement"),
]
_HEADING_RES = [(f, re.compile(p, re.I)) for f, p in HEADING_MAP]

CATEGORY_WORDS = {
    "Research": "paper research hypothesis dataset experiment phd thesis literature novelty baseline benchmark "
                "publication conference journal ablation study survey arxiv neurips cvpr icml",
    "Software": "app code api implement python javascript deploy backend frontend database server library "
                "repository github bug feature cli extension docker kubernetes",
    "AI/ML": "model training llm neural transformer fine-tune finetune inference embedding diffusion gpu "
             "pytorch tensorflow classifier",
    "Writing": "blog article essay book chapter draft story newsletter post write",
    "Business": "startup market customers revenue pricing business mvp sales marketing investor",
    "Hardware": "arduino circuit sensor pcb raspberry firmware robot 3d print microcontroller",
    "Learning": "learn course tutorial study curriculum practice understand",
}

GENERIC_TITLES = {"chatgpt", "claude", "gemini", "new chat", "untitled", "google gemini", "conversation", ""}

BULLET = re.compile(r"^\s*(?:[-*•▪◦]|\d+[.)]|[a-z][.)])\s+(.*)$")
CHECK_OPEN = re.compile(r"^\s*(?:[-*]\s*)?\[\s\]\s+(.*)$")
CHECK_DONE = re.compile(r"^\s*(?:[-*]\s*)?\[[xX✓]\]\s+(.*)$")
MD_HEADING = re.compile(r"^\s*#{1,6}\s+(.*?)\s*#*\s*$")
BOLD_LINE = re.compile(r"^\s*(?:\d+[.)]\s*)?\*\*(.+?)\*\*\s*:?\s*$")
COLON_HEAD = re.compile(r"^\s*(?:\d+[.)]\s*)?([A-Z][^.!?]{2,60}):\s*$")
NUM_HEAD = re.compile(r"^\s*(?:\d+[.)]|[IVX]+\.)\s+([A-Z][^.!?:]{2,60})\s*$")
IMPERATIVE = re.compile(
    r"^(implement|write|build|create|set ?up|collect|gather|run|train|evaluate|read|draft|design|test|add|"
    r"define|prepare|install|configure|prototype|benchmark|analy[sz]e|compare|survey|review|deploy|refactor|"
    r"document|outline|sketch|choose|pick|decide|measure|validate|replicate|reproduce|fine-?tune|download|"
    r"explore|investigate|start|finish|submit|email|contact|schedule|find|list|identify|clean|label)\b", re.I)
QUESTION_WORDS = re.compile(r"^(how|what|why|can|does|do|is|are|which|whether|to what extent|could|would|should|where|when)\b", re.I)


def _strip_md(s):
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
    s = re.sub(r"(?<!\w)[*_](.+?)[*_](?!\w)", r"\1", s)
    s = re.sub(r"`([^`]+)`", r"\1", s)
    s = re.sub(r"\[([^\]]+)\]\((?:[^)]+)\)", r"\1", s)
    return s.strip()


def _heading_text(line):
    for rx in (MD_HEADING, BOLD_LINE, COLON_HEAD, NUM_HEAD):
        m = rx.match(line)
        if m:
            txt = _strip_md(m.group(1)).strip(" :")
            if 1 <= len(txt) <= 80:
                return txt
    return None


def classify_heading(text):
    for field, rx in _HEADING_RES:
        if rx.search(text):
            return field
    return None


def _items_from_block(lines):
    items = []
    para = []
    for ln in lines:
        m = CHECK_OPEN.match(ln) or CHECK_DONE.match(ln) or BULLET.match(ln)
        if m:
            if para:
                items.append(" ".join(para))
                para = []
            items.append(_strip_md(m.group(1)))
        elif ln.strip():
            # continuation of the previous bullet if indented, otherwise paragraph text
            if items and ln.startswith(("  ", "\t")) and not para:
                items[-1] += " " + _strip_md(ln.strip())
            else:
                para.append(_strip_md(ln.strip()))
        else:
            if para:
                items.append(" ".join(para))
                para = []
    if para:
        items.append(" ".join(para))
    out = []
    for it in items:
        it = it.strip()
        if not it:
            continue
        # long paragraphs: keep first two sentences
        if len(it) > 320 and not BULLET.match(it):
            sents = re.split(r"(?<=[.!?])\s+", it)
            it = " ".join(sents[:2])
        out.append(it)
    return out


def sections(text):
    """Split one message into [(heading or None, [lines])]."""
    blocks = []
    cur_head, cur = None, []
    in_code = False
    for ln in text.split("\n"):
        if ln.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        h = _heading_text(ln)
        if h is not None:
            blocks.append((cur_head, cur))
            cur_head, cur = h, []
        else:
            cur.append(ln)
    blocks.append((cur_head, cur))
    return [(h, ls) for h, ls in blocks if h or any(x.strip() for x in ls)]


def guess_category(text):
    low = text.lower()
    best, score = "General", 0
    for cat, words in CATEGORY_WORDS.items():
        sc = sum(low.count(f" {w}") for w in words.split())
        if sc > score:
            best, score = cat, sc
    return best if score >= 2 else "General"


def _first_sentences(text, n=2, max_len=500):
    t = " ".join(_strip_md(x) for x in text.split("\n") if x.strip() and not _heading_text(x))
    sents = re.split(r"(?<=[.!?])\s+", t)
    out = " ".join(sents[:n]).strip()
    return out[:max_len]


def _title_from(conv_title, messages):
    t = clean(conv_title or "", 200, True)
    t = re.sub(r"\s*[-|–—]\s*(ChatGPT|Claude|Gemini|Google Gemini)\s*$", "", t, flags=re.I).strip()
    if t.lower() not in GENERIC_TITLES:
        return t[:120]
    for m in messages:
        if m["role"] == "assistant":
            for ln in m["text"].split("\n")[:12]:
                mh = MD_HEADING.match(ln)
                if mh:
                    cand = _strip_md(mh.group(1))
                    if 3 <= len(cand) <= 90 and classify_heading(cand) is None:
                        return cand
            break
    for m in messages:
        if m["role"] == "user":
            first = re.split(r"(?<=[.!?\n])\s", m["text"].strip(), maxsplit=1)[0]
            first = _strip_md(first)
            return (first[:77] + "…") if len(first) > 80 else first
    return "Untitled project"


def normalize_messages(messages):
    out = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role", "")).lower()
        role = "user" if role in ("user", "human", "you") else "assistant" if role else "assistant"
        text = clean(m.get("text", ""), 200_000)
        if text:
            out.append({"role": role, "text": text})
    return out


ROLE_LINE = re.compile(r"^\s*(?:#+\s*)?(you|user|me|human|chatgpt|assistant|claude|gemini|model|ai)\s*(?:said)?\s*:\s*(.*)$", re.I)


def split_transcript(text):
    """Best effort for pasted text with 'User:' / 'Assistant:' markers."""
    text = clean(text, 400_000)
    msgs, role, buf = [], None, []
    for ln in text.split("\n"):
        m = ROLE_LINE.match(ln)
        if m:
            if buf and role:
                msgs.append({"role": role, "text": "\n".join(buf).strip()})
            who = m.group(1).lower()
            role = "user" if who in ("you", "user", "me", "human") else "assistant"
            buf = [m.group(2)] if m.group(2) else []
        else:
            buf.append(ln)
    if buf:
        msgs.append({"role": role or "assistant", "text": "\n".join(buf).strip()})
    return [m for m in msgs if m["text"]]


def structure(messages, title="", url="", platform="", selection=""):
    """Main entry. Returns an editable project draft dict."""
    messages = normalize_messages(messages)
    selection = clean(selection, 100_000)
    if selection:
        messages = split_transcript(selection) or [{"role": "assistant", "text": selection}]
    url = clean_url(url)
    platform = (platform or platform_from_url(url) or "other").lower()

    found = {f: [] for f in FIELDS}
    questions_user, questions_asst = [], []
    done_items = []
    imperative_last = []

    n = len(messages)
    last_asst = max((i for i, x in enumerate(messages) if x["role"] == "assistant"), default=-1)
    for idx, m in enumerate(messages):
        recent = idx >= n - 4
        for head, lines in sections(m["text"]):
            field = classify_heading(head) if head else None
            items = _items_from_block(lines)
            for ln in lines:
                mo = CHECK_DONE.match(ln)
                if mo:
                    done_items.append(_strip_md(mo.group(1)))
                mo = CHECK_OPEN.match(ln)
                if mo:
                    found["next_tasks"].append(_strip_md(mo.group(1)))
            if field:
                if field in ("progress", "next_tasks", "open_questions") and not recent and idx < n - 1:
                    # earlier status/next-step sections are likely outdated; keep but de-prioritise
                    found[field].extend(items[:4])
                else:
                    found[field].extend(items)
            for it in items:
                one = it.strip()
                if one.endswith("?") and len(one) < 300:
                    (questions_user if m["role"] == "user" else questions_asst).append(one)
            if idx == last_asst:
                for ln in lines:
                    b = BULLET.match(ln)
                    if b and IMPERATIVE.match(_strip_md(b.group(1))):
                        imperative_last.append(_strip_md(b.group(1)))

    # research questions: explicit section first, then assistant question lines
    rq = found["research_questions"]
    if len(rq) < 2:
        rq += [q for q in questions_asst if QUESTION_WORDS.match(q)][:5]
    # unresolved: explicit section + questions the user asked in the last few messages
    oq = found["open_questions"]
    last_user_q = []
    for m in messages[-6:]:
        if m["role"] == "user":
            for s in re.split(r"(?<=[?])\s+", m["text"]):
                s = _strip_md(s.strip())
                if s.endswith("?") and 10 < len(s) < 300:
                    last_user_q.append(s)
    oq += last_user_q[-4:]
    tasks = found["next_tasks"] or imperative_last
    progress = found["progress"] + done_items

    all_text = "\n".join(m["text"] for m in messages)
    first_user = next((m["text"] for m in messages if m["role"] == "user"), "")
    overview = " ".join(found["overview"][:2])
    description = overview or _first_sentences(first_user, 3)
    if not description and messages:
        description = _first_sentences(messages[0]["text"], 3)

    draft = {
        "name": _title_from(title, messages),
        "description": clean(description, 1500),
        "category": guess_category(all_text),
        "objectives": clean_list(found["objectives"], 10, 400),
        "research_questions": clean_list(rq, 8, 300),
        "methodology": clean_list(found["methodology"], 10, 400),
        "tech_requirements": clean_list(found["tech_requirements"], 12, 300),
        "progress": clean_list(progress, 10, 300),
        "open_questions": clean_list(oq, 8, 300),
        "next_tasks": clean_list(tasks, 12, 200),
        "conversation_url": url,
        "source_platform": platform if platform in ("chatgpt", "claude", "gemini", "manual", "file") else "other",
        "message_count": len(messages),
    }
    draft["next_action"] = draft["next_tasks"][0] if draft["next_tasks"] else ""
    return draft


def transcript_text(messages, limit=400_000):
    parts = []
    for m in normalize_messages(messages):
        who = "You" if m["role"] == "user" else "Assistant"
        parts.append(f"## {who}\n{m['text']}")
    return clean("\n\n".join(parts), limit)
