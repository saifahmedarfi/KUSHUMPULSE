import time

from kushum.scheduler import Engine


def _chat(store, platform, key, title, t, days=1):
    conv, _ = store.upsert_conversation(platform, key, f"https://example.test/{platform}/{key}", title,
                                        last_visit=t, visit_days=days, first_seen=t)
    return conv["id"]


def _engine(store, cfg, personality):
    cfg["personality"] = personality
    cfg["reminders"]["daily_enabled"] = False
    cfg["reminders"]["inactivity_enabled"] = False
    return Engine(store, lambda: cfg)


def _shown(store, cand, t, answered=True):
    nid = store.record_notification(cand["key"], cand["event"], "x", "gentle", at=t)
    store.meta_set("chat_digest_mark", cand["mark"])
    if answered:                   # otherwise strict/chaotic repeat it, which is tested below
        store.set_notification_status(nid, "dismissed")


def test_new_chats_produce_a_digest(store, cfg):
    t = int(time.time())
    _chat(store, "chatgpt", "a", "Sketch a telescope mount", t - 600)
    _chat(store, "gemini", "b", "", t - 300)
    c, _ = _engine(store, cfg, "gentle").evaluate(t)
    assert c and c["event"] == "chat_digest"
    assert len(c["chat_ids"]) == 2
    # the titled chat is the one suggested as a project
    conv = store.get_conversation(int(c["key"].rsplit(":", 1)[1]))
    assert conv["title"] == "Sketch a telescope mount"


def test_digest_paced_by_personality(store, cfg):
    t = int(time.time())
    _chat(store, "claude", "a", "Convert notes to LaTeX", t - 600)
    first, _ = _engine(store, cfg, "gentle").evaluate(t)
    _shown(store, first, t)
    # a new chat 3 hours later: chaotic (2 h) tells you, gentle (6 h) and strict (4 h) wait
    later = t + 3 * 3600
    _chat(store, "chatgpt", "b", "Tune the synth filter", later - 60)
    assert _engine(store, cfg, "gentle").evaluate(later)[0] is None
    assert _engine(store, cfg, "strict").evaluate(later)[0] is None
    c, _ = _engine(store, cfg, "chaotic").evaluate(later)
    assert c and c["event"] == "chat_digest" and c["chat_ids"] == [store.conn.execute(
        "SELECT id FROM conversations WHERE conv_key='b'").fetchone()[0]]


def test_nothing_new_means_no_digest(store, cfg):
    t = int(time.time())
    _chat(store, "gemini", "a", "Garden layout ideas", t - 600)
    c, _ = _engine(store, cfg, "chaotic").evaluate(t)
    _shown(store, c, t)
    assert _engine(store, cfg, "chaotic").evaluate(t + 3 * 3600)[0] is None


def test_chats_already_handled_are_left_out(store, cfg):
    t = int(time.time())
    cid = _chat(store, "chatgpt", "a", "Old idea", t - 600)
    store.conn.execute("UPDATE conversations SET status='ignored' WHERE id=?", (cid,))
    assert _engine(store, cfg, "chaotic").evaluate(t)[0] is None


def test_unanswered_digest_repeats_for_chaotic(store, cfg):
    t = int(time.time())
    _chat(store, "chatgpt", "a", "Sketch a telescope mount", t - 600)
    c, _ = _engine(store, cfg, "chaotic").evaluate(t)
    _shown(store, c, t, answered=False)
    r, _ = _engine(store, cfg, "chaotic").evaluate(t + 41 * 60)
    assert r and r["event"] == "chat_digest" and r.get("repeat")
    assert _engine(store, cfg, "gentle").evaluate(t + 41 * 60)[0] is None
