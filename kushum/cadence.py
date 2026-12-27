"""How often each personality nudges you.

The user's settings are the gentle baseline. Strict and chaotic tighten them:
shorter inactivity thresholds, a shorter gap between nudges, higher hourly and
daily caps, regular check-ins about the top project, and repeats of reminders
that were left unanswered. Quiet hours and the global caps still apply, so a
louder cat can never turn into a notification loop.
"""
import copy
import random

PROFILES = {
    # baseline: exactly what the settings say, plus a calm check-in now and then
    "gentle": {"inactivity": 1.0, "gap": 1.0, "per_hour": 1.0, "per_day": 1.0,
               "checkin_hours": (5.0, 5.0), "repeat_minutes": 0, "repeat_max": 0, "chat_gap_hours": 6},
    # persistent: twice as quick to notice idle projects, repeats what you ignored
    "strict": {"inactivity": 0.5, "gap": 0.75, "per_hour": 1.34, "per_day": 1.5,
               "checkin_hours": (2.5, 2.5), "repeat_minutes": 90, "repeat_max": 2, "chat_gap_hours": 4},
    # frequent and unpredictable: random check-in intervals, keeps poking until answered
    "chaotic": {"inactivity": 0.25, "gap": 0.5, "per_hour": 2.0, "per_day": 2.0,
                "checkin_hours": (0.75, 2.0), "repeat_minutes": 40, "repeat_max": 4, "chat_gap_hours": 2},
}

REPEAT_WINDOW = 24 * 3600     # only reminders from the last day are repeated


def profile(cfg):
    return PROFILES.get(cfg.get("personality"), PROFILES["gentle"])


def apply(cfg):
    """Settings as the scheduler should use them for the current personality."""
    pr = profile(cfg)
    out = copy.deepcopy(cfg)
    rc, lm = out["reminders"], out["limits"]
    rc["inactivity_gentle_hours"] = max(1.0, rc["inactivity_gentle_hours"] * pr["inactivity"])
    rc["inactivity_strong_hours"] = max(rc["inactivity_gentle_hours"] + 1,
                                        rc["inactivity_strong_hours"] * pr["inactivity"])
    rc["absence_days"] = max(1.0, rc["absence_days"] * max(pr["inactivity"], 0.5))
    rc["chat_followup_hours"] = max(1.0, rc["chat_followup_hours"] * pr["inactivity"])
    if lm["min_gap_minutes"]:            # 0 means "no gap" and stays 0
        lm["min_gap_minutes"] = max(1.0, lm["min_gap_minutes"] * pr["gap"])
    lm["max_per_hour"] = max(1, round(lm["max_per_hour"] * pr["per_hour"]))
    lm["max_per_day"] = max(1, round(lm["max_per_day"] * pr["per_day"]))
    return out


def checkin_interval(cfg, base):
    """Seconds between check-ins. Chaotic picks a random interval, fixed per `base`
    so repeated evaluations agree on when the next poke is due."""
    lo, hi = profile(cfg)["checkin_hours"]
    hours = lo if lo == hi else random.Random(int(base)).uniform(lo, hi)
    return int(hours * 3600)


def chat_gap(cfg):
    return int(profile(cfg)["chat_gap_hours"] * 3600)


def repeat_rule(cfg):
    """(seconds between repeats, max repeats) for unanswered reminders; (0, 0) = never."""
    pr = profile(cfg)
    return int(pr["repeat_minutes"] * 60), pr["repeat_max"]
