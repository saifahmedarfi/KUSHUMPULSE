import time

from kushum import cadence
from kushum.scheduler import Engine


def _project(store, name, idle_hours, t):
    pid = store.create_project(name, status="in_progress")
    store.conn.execute("UPDATE projects SET last_activity_at=?, created_at=? WHERE id=?",
                       (t - int(idle_hours * 3600), t - int(idle_hours * 3600), pid))
    return pid


def _engine(store, cfg, personality):
    cfg["personality"] = personality
    cfg["reminders"]["chat_followup_enabled"] = False
    return Engine(store, lambda: cfg)


def test_profiles_scale_settings(cfg):
    for name, gap, per_day, idle in (("gentle", 20, 12, 24), ("strict", 15, 18, 12), ("chaotic", 10, 24, 6)):
        cfg["personality"] = name
        e = cadence.apply(cfg)
        assert e["limits"]["min_gap_minutes"] == gap
        assert e["limits"]["max_per_day"] == per_day
        assert e["reminders"]["inactivity_gentle_hours"] == idle
    assert cfg["limits"]["min_gap_minutes"] == 20          # the saved settings are untouched


def test_idle_project_noticed_sooner_by_louder_cats(store, cfg):
    t = int(time.time())
    _project(store, "Thesis", 8, t)                         # idle for 8 hours
    assert _engine(store, cfg, "gentle").evaluate(t)[0] is None
    assert _engine(store, cfg, "strict").evaluate(t)[0] is None
    c, _ = _engine(store, cfg, "chaotic").evaluate(t)
    assert c and c["event"] == "inactive_1"


def test_check_in_pace(store, cfg):
    t = int(time.time())
    pid = _project(store, "Thesis", 1, t)
    seed = store.record_notification("seed", "custom", "m", "gentle", project_id=pid, at=t)
    store.set_notification_status(seed, "acted")             # answered, so nothing repeats
    for name, hours in (("gentle", 5), ("strict", 2.5)):
        eng = _engine(store, cfg, name)
        assert eng.evaluate(t + int(hours * 3600) - 60)[0] is None
        c, _ = eng.evaluate(t + int(hours * 3600) + 1)
        assert c and c["event"] == "check_in" and c["project_id"] == pid
    # chaotic: a random interval between 45 min and 2 h, stable for the same starting point
    eng = _engine(store, cfg, "chaotic")
    iv = cadence.checkin_interval(cfg, t)
    assert 45 * 60 <= iv <= 2 * 3600 and iv == cadence.checkin_interval(cfg, t)
    assert eng.evaluate(t + iv - 60)[0] is None
    assert eng.evaluate(t + iv + 1)[0]["event"] == "check_in"


def test_unanswered_repeats_only_for_strict_and_chaotic(store, cfg):
    cfg["limits"]["min_gap_minutes"] = 0
    t = int(time.time())
    rid = store.add_reminder("Call the lab", "once", at=t - 5)
    eng = _engine(store, cfg, "gentle")
    c, _ = eng.evaluate(t)
    store.record_notification(c["key"], c["event"], "m", "gentle", reminder_id=rid, at=t)
    store.reminder_fired(rid, t)
    assert eng.evaluate(t + 3 * 3600)[0] is None            # gentle never repeats

    eng = _engine(store, cfg, "strict")
    assert eng.evaluate(t + 80 * 60)[0] is None
    shows = 1
    at = t
    while True:
        at += 90 * 60 + 1
        c, _ = eng.evaluate(at)
        if not c:
            break
        assert c["key"].startswith("rem:") and c.get("repeat")
        store.record_notification(c["key"], c["event"], "m", "strict", at=at)
        shows += 1
    assert shows == 3                                        # original + 2 repeats

    # answering stops the repeats
    n = store.notification_by_key(c["key"] if c else f"rem:{rid}:{t - 5}")
    store.set_notification_status(n["id"], "acted")
    assert _engine(store, cfg, "chaotic").evaluate(at + 3600)[0] is None


def test_repeat_skips_stale_inactivity(store, cfg):
    cfg["limits"]["min_gap_minutes"] = 0
    t = int(time.time())
    pid = _project(store, "Paper", 10, t)
    eng = _engine(store, cfg, "chaotic")
    c, _ = eng.evaluate(t)
    assert c["event"] == "inactive_1"
    store.record_notification(c["key"], c["event"], "m", "chaotic", project_id=pid, at=t)
    store.touch_activity(pid, "detected", "worked on it", at=t + 60)
    c2, _ = eng.evaluate(t + 41 * 60)
    assert not (c2 and c2.get("repeat"))
