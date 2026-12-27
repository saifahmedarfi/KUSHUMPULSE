"""AI chats: URL recognition, Firefox history reader, auto-sync endpoints, follow-up reminders."""
import sqlite3
import threading
import time

import pytest

from kushum import chats, db
from kushum.scheduler import Engine

from test_web import free_port, req

EXT = {"Origin": "moz-extension://1234-abcd"}
CLAUDE_URL = "https://claude.ai/chat/0b6c2d1e-1111-2222-3333-444455556666"
PLAN = [{"role": "user", "text": "I want to build a sparse-view CT reconstruction project. Plan it?"},
        {"role": "assistant", "text": "## Objectives\n- Reconstruct from 20 views\n- Beat FBP\n"
                                      "## Methodology\n- Diffusion prior with data consistency\n"
                                      "## Next steps\n- Download LIDC\n- Implement FBP baseline\n- Train the prior"}]


def test_identify():
    assert chats.identify("https://chatgpt.com/c/68a1f0b2-aaaa-bbbb-cccc-1234567890ab")[0] == "chatgpt"
    assert chats.identify("https://chatgpt.com/g/g-p-abc-mosaic/c/68a1f0b2-aaaa-bbbb")[1] == "chatgpt:68a1f0b2-aaaa-bbbb"
    assert chats.identify(CLAUDE_URL + "?x=1")[2] == CLAUDE_URL
    assert chats.identify("https://gemini.google.com/app/3f9a1c22be01")[0] == "gemini"
    assert chats.identify("https://gemini.google.com/u/1/app/3f9a1c22be01")[0] == "gemini"
    for bad in ("https://chatgpt.com/", "https://claude.ai/new", "https://evil.com/chat/123456789",
                "https://gemini.google.com/app", "http://claude.ai/chat/0b6c2d1e-1111", None):
        assert chats.identify(bad) is None
    assert chats.clean_title("Sparse CT plan - Claude") == "Sparse CT plan"
    assert chats.clean_title("ChatGPT") == ""


def make_places(path, rows):
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE moz_places (id INTEGER PRIMARY KEY, url TEXT, title TEXT, last_visit_date INTEGER);
        CREATE TABLE moz_historyvisits (id INTEGER PRIMARY KEY, place_id INTEGER, visit_date INTEGER);
    """)
    for i, (url, title, visits) in enumerate(rows, 1):
        con.execute("INSERT INTO moz_places VALUES (?,?,?,?)", (i, url, title, max(visits) * 1_000_000))
        for v in visits:
            con.execute("INSERT INTO moz_historyvisits(place_id, visit_date) VALUES (?,?)", (i, v * 1_000_000))
    con.commit()
    con.close()


def test_firefox_history_reader(tmp_path, monkeypatch):
    from kushum import firefox
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    prof = tmp_path / "ff" / "abcd.default"
    prof.mkdir(parents=True)
    t = int(time.time())
    make_places(prof / "places.sqlite", [
        (CLAUDE_URL, "Sparse CT plan - Claude", [t - 3 * 86400, t - 86400, t - 60]),
        ("https://chatgpt.com/c/68a1f0b2-aaaa-bbbb-cccc-1234567890ab", "MOSAIC", [t - 7200]),
        ("https://chatgpt.com/g/g-p-x/c/68a1f0b2-aaaa-bbbb-cccc-1234567890ab", "MOSAIC", [t - 100]),
        ("https://www.bank.example/account", "My bank", [t - 50]),          # must never be read
        ("https://chatgpt.com/", "ChatGPT", [t - 10]),                        # not a conversation
    ])
    assert firefox.profiles(tmp_path / "ff") == [prof]
    rows = {r["key"]: r for r in firefox.read_conversations(prof)}
    assert set(rows) == {"claude:0b6c2d1e-1111-2222-3333-444455556666", "chatgpt:68a1f0b2-aaaa-bbbb-cccc-1234567890ab"}
    c = rows["claude:0b6c2d1e-1111-2222-3333-444455556666"]
    assert c["visit_days"] == 3 and c["last_visit"] == t - 60 and c["first_visit"] == t - 3 * 86400
    assert rows["chatgpt:68a1f0b2-aaaa-bbbb-cccc-1234567890ab"]["last_visit"] == t - 100   # merged duplicates
    assert not any(p.name.startswith("kushum-ff-") for p in tmp_path.iterdir())          # temp copy removed
    # incremental: nothing newer than the newest visit
    newest = max(r["last_us"] for r in rows.values())
    assert firefox.read_conversations(prof, newest) == []


def test_upsert_and_link_by_url(store):
    pid = store.create_project("Sparse CT", conversation_url=CLAUDE_URL)
    conv, created = store.upsert_conversation("claude", "claude:x1", CLAUDE_URL, "Sparse CT plan", last_visit=100)
    assert created and conv["status"] == "linked" and conv["project_id"] == pid
    conv, created = store.upsert_conversation("claude", "claude:x1", CLAUDE_URL, "", last_visit=50)
    assert not created and conv["last_visit"] == 100 and conv["title"] == "Sparse CT plan"   # never downgraded
    old, _ = store.upsert_conversation("gemini", "gemini:ab12cd", "https://gemini.google.com/app/ab12cd", "Old",
                                       last_visit=10, initial_status="old")
    assert old["status"] == "old"
    again, _ = store.upsert_conversation("gemini", "gemini:ab12cd", "https://gemini.google.com/app/ab12cd", "Old",
                                         last_visit=int(time.time()))
    assert again["status"] == "inbox"          # came back to an old chat
    assert store.stats()["new_chats"] == 1


def test_chat_followup_reminder(store, cfg):
    eng = Engine(store, lambda: cfg)
    t = int(time.time())
    draft = chats.structure(PLAN, "Sparse CT", CLAUDE_URL, "claude")
    score = chats.project_score(draft)
    assert score >= chats.PROJECT_SCORE_MIN
    conv, _ = store.upsert_conversation("claude", "claude:x2", CLAUDE_URL, "Sparse CT", last_visit=t - 3600,
                                        first_seen=t - 30 * 3600, messages=PLAN, chash="h", score=score,
                                        source="extension")
    store.upsert_conversation("chatgpt", "chatgpt:small", "https://chatgpt.com/c/small123", "Quick question",
                              last_visit=t - 3600, first_seen=t - 30 * 3600)          # not project-like
    cand, _ = eng.evaluate(t)
    assert cand and cand["event"] == "chat_followup" and cand["conversation_id"] == conv["id"]
    store.record_notification(cand["key"], "chat_followup", "msg", "gentle", at=t)
    cand2, wake = eng.evaluate(t + 60)
    assert cand2 is None or cand2["event"] != "chat_followup"          # once, and at most every 6 h
    # turning it into a project
    pid = chats.create_project_from(store, store.get_conversation(conv["id"]))
    p = store.get_project(pid)
    assert p["conversation_url"] == CLAUDE_URL and len(p["tasks"]) == 3 and "20 views" in p["objectives"]
    assert store.get_conversation(conv["id"])["status"] == "linked"
    assert len(store.list_captures(pid)) == 1


@pytest.fixture
def live(isolated, monkeypatch):
    """A real Service (no D-Bus) with its capture server and a GLib loop in a thread."""
    from gi.repository import GLib
    from kushum import config
    from kushum.service import Service
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(isolated))
    svc = Service()
    svc.cfg = config.validate({"capture": {"port": free_port()}})
    from kushum.webserver import CaptureServer
    svc.web = CaptureServer(svc, svc.cfg["capture"]["port"])
    svc.web.start()
    loop = GLib.MainLoop()
    th = threading.Thread(target=loop.run, daemon=True)
    th.start()
    yield svc
    svc.web.stop()
    loop.quit()


def test_sync_idea_status_and_make_project(live):
    srv = live.web
    payload = {"platform": "claude", "url": CLAUDE_URL, "title": "Sparse CT plan - Claude", "messages": PLAN}
    st, body, _ = req(srv, "POST", "/api/sync", payload, {"Origin": "https://claude.ai"})
    assert st == 403                                                   # web pages can't push data
    st, body, _ = req(srv, "POST", "/api/sync", payload, EXT)
    assert st == 200 and body["status"] == "inbox" and body["looks_like_project"]
    st, body, _ = req(srv, "POST", "/api/sync", payload, EXT)
    assert body.get("unchanged")                                       # same content: no work
    st, s, _ = req(srv, "POST", "/api/chat-status", {"url": CLAUDE_URL}, EXT)
    assert s["known"] and s["looks_like_project"] and s["title"] == "Sparse CT plan" and s["project"] is None
    st, r, _ = req(srv, "POST", "/api/chat-to-project", {"url": CLAUDE_URL}, EXT)
    assert r["ok"] and r["id"]
    st, s, _ = req(srv, "POST", "/api/chat-status", {"url": CLAUDE_URL}, EXT)
    assert s["project"]["id"] == r["id"] and s["status"] == "linked"
    # continuing the chat counts as work on the project and refreshes its transcript
    before = live.store.get_project(r["id"])["last_activity_at"]
    more = dict(payload, messages=PLAN + [{"role": "user", "text": "Done with the baseline, what next?"}])
    time.sleep(1.1)
    st, body, _ = req(srv, "POST", "/api/sync", more, EXT)
    assert body["project_id"] == r["id"]
    assert live.store.get_project(r["id"])["last_activity_at"] > before
    assert "baseline, what next" in live.store.get_capture(live.store.list_captures(r["id"])[0]["id"])["raw_text"]
    # ideas from Firefox
    st, body, _ = req(srv, "POST", "/api/idea", {"text": "Try a learned regulariser", "url": "https://x.org/p"}, EXT)
    assert st == 200 and "Try a learned regulariser" in live.store.list_ideas()[0]["text"]
    st, body, _ = req(srv, "POST", "/api/idea", {"text": "x"}, {"Origin": "https://evil.example"})
    assert st == 403
    # a non-conversation page is not stored
    st, body, _ = req(srv, "POST", "/api/sync", dict(payload, url="https://claude.ai/new"), EXT)
    assert body["ok"] is False


def test_history_scan_backfill_and_activity(live, tmp_path, monkeypatch):
    from kushum import firefox
    t = int(time.time())
    prof = tmp_path / "ffroot" / "p.default"
    prof.mkdir(parents=True)
    make_places(prof / "places.sqlite", [
        (CLAUDE_URL, "Recent plan - Claude", [t - 3600]),
        ("https://gemini.google.com/app/aa11bb22cc33", "Ancient idea", [t - 90 * 86400]),
    ])
    monkeypatch.setattr(firefox, "profiles", lambda root=None: [prof])
    live.scan_history()
    rows = {c["title"]: c for c in live.store.list_conversations()}
    assert rows["Recent plan"]["status"] == "inbox" and rows["Ancient idea"]["status"] == "old"
    pid = live.store.create_project("Recent plan")
    live.store.link_conversation(rows["Recent plan"]["id"], pid)
    live.store.conn.execute("UPDATE projects SET last_activity_at=? WHERE id=?", (t - 86400, pid))
    # a new visit appears in Firefox history -> counts as activity on the linked project
    con = sqlite3.connect(prof / "places.sqlite")
    con.execute("UPDATE moz_places SET last_visit_date=? WHERE url=?", ((t - 5) * 1_000_000, CLAUDE_URL))
    con.commit()
    con.close()
    live.scan_history()
    assert live.store.get_project(pid)["last_activity_at"] == t - 5
    assert db.STATUSES  # sanity
