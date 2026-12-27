import json
import time

import pytest

from kushum import config, db, parse, importers
from kushum.scheduler import Engine
from kushum.schedule_util import next_fire, in_window


def test_project_crud_and_search(store):
    pid = store.create_project("MOSAIC", description="Multi-view stereo", category="Research", priority=3,
                               status="planned", conversation_url="javascript:alert(1)")
    p = store.get_project(pid)
    assert p["name"] == "MOSAIC" and p["conversation_url"] == ""   # unsafe URL dropped
    t1 = store.add_task(pid, "Read related work")
    store.add_task(pid, "Write baseline")
    assert [r["name"] for r in store.list_projects(q="stereo")] == ["MOSAIC"]
    assert [r["name"] for r in store.list_projects(q="baseline")] == ["MOSAIC"]  # task text searchable
    store.set_task_done(t1)
    assert store.list_projects()[0]["first_task"] == "Write baseline"
    store.update_project(pid, status="archived")
    assert store.list_projects() == []                       # archived hidden by default
    assert store.get_project(pid) is not None                # never deleted automatically
    with pytest.raises(ValueError):
        store.create_project("   ")


def test_sanitising(store):
    pid = store.create_project("Bad\x00Name\u202e", notes="x" * 100_000)
    p = store.get_project(pid)
    assert p["name"] == "BadName" and len(p["notes"]) <= 50_000


def test_config_validation_and_corruption(isolated):
    from kushum import paths
    c = config.validate({"personality": "evil", "limits": {"max_per_hour": -5}, "quiet_hours": {"start": "99:00"},
                         "llm": {"endpoint": "https://api.example.com"}})
    assert c["personality"] == "gentle"
    assert c["limits"]["max_per_hour"] == 1
    assert c["quiet_hours"]["start"] == "23:00"
    assert c["llm"]["endpoint"].startswith("http://127.0.0.1")  # never a remote endpoint
    paths.config_path().parent.mkdir(parents=True, exist_ok=True)
    paths.config_path().write_text("{not json")
    c2 = config.load()
    assert c2["personality"] == "gentle"
    assert list(paths.config_dir().glob("settings.json.corrupt-*"))


def test_next_fire():
    base = int(time.mktime((2026, 12, 21, 9, 0, 0, 0, 0, -1)))  # Monday 09:00 local
    r = {"kind": "daily", "time_of_day": "10:00"}
    assert next_fire(r, base) == base + 3600
    r = {"kind": "weekly", "time_of_day": "10:00", "days": json.dumps([2])}  # Wednesday
    assert next_fire(r, base) == base + 2 * 86400 + 3600
    r = {"kind": "interval", "interval_minutes": 30, "created_at": base}
    assert next_fire(r, base + 10) == base + 1800
    r = {"kind": "once", "at": base - 100}
    assert next_fire(r, base) == base - 100                # missed one-shot still fires
    r["last_fired_at"] = base
    assert next_fire(r, base) is None
    assert in_window(int(time.mktime((2026, 12, 21, 23, 30, 0, 0, 0, -1))), "23:00", "08:00")
    assert not in_window(int(time.mktime((2026, 12, 21, 12, 0, 0, 0, 0, -1))), "23:00", "08:00")


def _age(store, pid, hours):
    store.conn.execute("UPDATE projects SET last_activity_at=? WHERE id=?", (int(time.time() - hours * 3600), pid))


def test_inactivity_escalation_and_no_loop(store, cfg):
    eng = Engine(store, lambda: cfg)
    pid = store.create_project("MOSAIC", status="in_progress")
    t = int(time.time())
    assert eng.evaluate(t)[0] is None
    _age(store, pid, 30)
    cand, wake = eng.evaluate(t)
    assert cand["event"] == "inactive_1"
    store.record_notification(cand["key"], cand["event"], "msg", "gentle", at=t)
    # same key never fires again, no matter how often we evaluate
    for i in range(50):
        c, w = eng.evaluate(t + 5 + i)
        assert c is None
        assert w > t + 5 + i
    _age(store, pid, 80)
    c, _ = eng.evaluate(t + 3600 * 2)
    assert c["event"] == "inactive_2"


def test_rate_limits_and_quiet_hours(store, cfg):
    cfg["limits"]["min_gap_minutes"] = 20
    eng = Engine(store, lambda: cfg)
    for i in range(3):
        _age(store, store.create_project(f"P{i}", status="in_progress"), 30)
    t = int(time.time())
    c, wake = eng.evaluate(t)
    store.record_notification(c["key"], c["event"], "m", "gentle", at=t)
    c2, wake2 = eng.evaluate(t + 60)
    assert c2 is None and wake2 == t + 20 * 60        # deferred by min gap, not dropped
    c3, _ = eng.evaluate(t + 20 * 60 + 1)
    assert c3 is not None
    cfg["quiet_hours"].update(enabled=True, start="00:00", end="23:59")
    c4, _ = eng.evaluate(t + 3 * 3600)
    assert c4 is None


def test_snooze_refires_once(store, cfg):
    cfg["limits"]["min_gap_minutes"] = 0
    eng = Engine(store, lambda: cfg)
    pid = store.create_project("X", status="planned")
    _age(store, pid, 30)
    t = int(time.time())
    c, _ = eng.evaluate(t)
    nid = store.record_notification(c["key"], c["event"], "m", "gentle", project_id=pid, at=t)
    store.set_notification_status(nid, "snoozed", t + 600)
    assert eng.evaluate(t + 300)[0] is None
    c2, _ = eng.evaluate(t + 601)
    assert c2 and c2.get("refire") and c2["key"] == c["key"]
    store.record_notification(c2["key"], c2["event"], "m", "gentle", at=t + 601)
    assert eng.evaluate(t + 700)[0] is None


def test_deadlines_and_custom(store, cfg):
    cfg["limits"]["min_gap_minutes"] = 0
    eng = Engine(store, lambda: cfg)
    t = int(time.time())
    pid = store.create_project("Paper", status="in_progress", deadline=t + 20 * 3600)
    c, _ = eng.evaluate(t)
    assert c["event"] == "deadline_soon" and c["key"].endswith(":24")
    store.record_notification(c["key"], c["event"], "m", "gentle", at=t)
    rid = store.add_reminder("Stand up", "once", at=t - 5)
    c, _ = eng.evaluate(t + 1)
    assert c["event"] == "custom" and c["reminder_id"] == rid


def test_session_suppresses_nags(store, cfg):
    eng = Engine(store, lambda: cfg)
    a = store.create_project("A", status="in_progress")
    b = store.create_project("B", status="in_progress")
    _age(store, b, 30)
    store.start_session(a)
    assert eng.evaluate(int(time.time()))[0] is None


CONVO = [
    {"role": "user", "text": "I want to build MOSAIC, a multi-view stereo benchmark for my PhD. How should I start?"},
    {"role": "assistant", "text": """# MOSAIC: Multi-view Stereo Benchmark

## Objectives
- Build a benchmark with diverse scenes
- Evaluate learned MVS methods fairly

## Research Questions
1. How do learned MVS methods generalise to unseen lighting?
2. Which metrics correlate with human judgement?

## Methodology
- Capture 50 scenes with a calibrated rig
- Compare against COLMAP baselines

## Technical Requirements
- PyTorch, COLMAP, Open3D
- GPU with 24 GB

## Next Steps
- [ ] Draft the capture protocol
- [ ] Set up the COLMAP baseline
- [x] Pick candidate scenes
"""},
    {"role": "user", "text": "Great. What about licensing of the scenes? Should I worry about privacy?"},
]


def test_parse_structure():
    d = parse.structure(CONVO, title="MOSAIC benchmark - ChatGPT", url="https://chatgpt.com/c/abc")
    assert d["name"] == "MOSAIC benchmark"
    assert d["source_platform"] == "chatgpt"
    assert "Build a benchmark with diverse scenes" in d["objectives"]
    assert any("generalise" in q for q in d["research_questions"])
    assert "Capture 50 scenes with a calibrated rig" in d["methodology"]
    assert any("PyTorch" in x for x in d["tech_requirements"])
    assert d["next_tasks"][:2] == ["Draft the capture protocol", "Set up the COLMAP baseline"]
    assert "Pick candidate scenes" in d["progress"]
    assert any("licensing" in q for q in d["open_questions"])
    assert d["category"] == "Research"
    d2 = parse.structure(CONVO, title="ChatGPT")
    assert d2["name"].startswith("MOSAIC")


def test_parse_pasted_transcript():
    msgs = parse.split_transcript("User: plan a blog\nAssistant: **Next steps**\n- Write outline\n- Draft intro")
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    d = parse.structure(msgs)
    assert d["next_tasks"] == ["Write outline", "Draft intro"]


def test_importers(tmp_path):
    chatgpt = [{"title": "MOSAIC", "conversation_id": "c1", "create_time": 1700000000, "current_node": "b",
                "mapping": {"a": {"message": {"author": {"role": "user"}, "content": {"parts": ["hi"]}}, "parent": None},
                            "b": {"message": {"author": {"role": "assistant"}, "content": {"parts": ["hello"]}},
                                  "parent": "a"}}}]
    f = tmp_path / "conversations.json"
    f.write_text(json.dumps(chatgpt))
    convs = importers.load_file(f)
    assert convs[0]["platform"] == "chatgpt" and len(convs[0]["messages"]) == 2
    assert convs[0]["url"] == "https://chatgpt.com/c/c1"
    claude = [{"uuid": "u1", "name": "Idea", "chat_messages": [{"sender": "human", "text": "x"},
                                                               {"sender": "assistant", "text": "y"}]}]
    f.write_text(json.dumps(claude))
    convs = importers.load_file(f)
    assert convs[0]["platform"] == "claude" and convs[0]["url"].endswith("/u1")
    md = tmp_path / "notes.md"
    md.write_text("# My idea\nUser: a\nAssistant: b")
    assert importers.load_file(md)[0]["title"] == "My idea"
    with pytest.raises(importers.ImportError_):
        f.write_text("[1,2]")
        importers.load_file(f)
