"""The cat's voice: message templates per personality and situation.

Placeholders: {project} {task} {days} {hours} {when} {name} {cat} {title} {platform}
"""
import random

from .schedule_util import local

MESSAGES = {
    "gentle": {
        "check_in": ["Just checking in. How is {project} going?", "A gentle nudge: {project} could use ten minutes today.",
                     "Thinking of {project}. Next up: {task}."],
        "chat_digest": ["{chats} since I last looked ({breakdown}). “{title}” caught my eye. Worth keeping as a project?",
                        "You've been busy with your AIs: {breakdown}. Shall we turn “{title}” into a project?"],
        "chat_return": ["You keep coming back to “{title}” in {platform} ({visits}). Want me to track it as a project?",
                        "“{title}” in {platform} seems important to you ({visits}). Make it a project?"],
        "chat_followup": ["You started “{title}” in {platform} {when}. Want me to keep it alive as a project?",
                          "“{title}” ({platform}) looked like a real plan. Shall we make it a project?"],
        "chat_detected": ["Ooh, “{title}” in {platform} looks like a plan. Make it a project?",
                          "I noticed a promising {platform} chat: “{title}”. Keep it?"],
        "chat_imported": ["Done! {project} is a project now. I'll keep it alive.", "{project} saved from your chat 🐾"],
        "greet_morning": ["Good morning{name}! Ready to work on {project}?", "Morning{name} ☀ {project} is waiting for you.",
                          "A fresh day for {project}. Shall we?"],
        "greet_afternoon": ["Hey{name}! Ready to work on {project}?", "Afternoon check-in: how about a little {project}?",
                            "{project} would love some attention today."],
        "greet_evening": ["Evening{name}. A small step on {project}?", "Wind-down time. Maybe one tiny task on {project}?"],
        "greet_empty": ["Hi{name}! Tell me about your next big idea.", "No projects yet. What are we building?",
                        "I'm here whenever an idea shows up."],
        "all_clear": ["All caught up. Nice work{name}!", "Nothing urgent. I'll keep watch."],
        "inactive_1": ["Hey, remember {project}? It's been {days}.", "{project} hasn't heard from you in {days}. Just a nudge.",
                       "Hey, remember that idea you were excited about? {project} is still here."],
        "inactive_2": ["{days}… {project} is starting to miss you.","It's been {days} since you touched {project}. Shall we restart gently?",
                       "{project} is getting dusty. Maybe just open the folder?"],
        "absent": ["Do I even live here anymore? It's been {days}.", "I missed you! It's been {days} since any project work."],
        "deadline_soon": ["{project} is due {when}. You've got this.", "Friendly heads-up: {project} deadline {when}."],
        "overdue": ["{project} passed its deadline {when}. Want to reschedule or push through?"],
        "task_due": ["“{task}” is due {when}.", "Reminder: “{task}” for {project} is due {when}."],
        "daily_session": ["Time for your daily work session. Top pick: {project}.", "Daily session time! How about {project}?"],
        "custom": ["{title}"],
        "start_working": ["Finally! Let's get this done.", "Yay, {project} time! I'll keep you company.", "Let's go! One step at a time."],
        "stop_working": ["Nice session on {project}. Rest well.", "Good work. I saved your progress time."],
        "task_done": ["Done! “{task}” ✓", "Look at you go! One less thing.", "That's how it's done ✨"],
        "project_done": ["You finished {project}! I'm so proud of you!", "{project} complete! Celebration time 🎉"],
        "ignored": ["I see how it is… I'll be here.", "Busy? That's okay. I'll ask again later."],
        "new_project": ["Ooh, a new project: {project}! Tell me more.", "{project}? Sounds exciting!"],
        "idea_captured": ["Idea saved! I'll keep it warm.", "Got it. Ideas are precious."],
        "snoozed": ["Okay, I'll ask again {when}.", "Snoozed. See you {when}."],
        "dismissed": ["Alright, I'll drop it."],
        "late_night": ["It's late. Sleep is productive too… zzz", "zzz… it's late, go rest."],
        "welcome_back": ["Welcome back{name}!", "There you are!"],
    },
    "strict": {
        "check_in": ["Check-in: {project}. Next task: {task}. Do it now.", "Status check. {project} needs progress. Start: {task}.",
                     "Still on track with {project}? Prove it. {task}."],
        "chat_digest": ["{chats} ({breakdown}). Triage them, starting with “{title}”.",
                        "AI inbox: {breakdown}. Decide on “{title}” now."],
        "chat_return": ["“{title}” ({platform}): opened {visits}. That's a project. Track it."],
        "chat_followup": ["“{title}” ({platform}, {when}): plan or noise? Decide now.",
                          "You planned “{title}” in {platform} {when}. Make it a project or drop it."],
        "chat_detected": ["“{title}” in {platform} has a plan. Track it as a project?"],
        "chat_imported": ["{project} is now tracked. First task: do it."],
        "greet_morning": ["Morning. Priority today: {project}.", "Start with {project}. Next action: {task}."],
        "greet_afternoon": ["{project} needs progress today. Next: {task}.", "Focus. {project}. Now."],
        "greet_evening": ["Still time for one task on {project}: {task}."],
        "greet_empty": ["No projects tracked. Add one.", "Empty board. Capture your next project."],
        "all_clear": ["No overdue work. Keep it that way."],
        "inactive_1": ["{project}: no activity for {days}. Resume it.", "{days} without touching {project}. Open it."],
        "inactive_2": ["{days}. {project} is stalling. Do the next task now: {task}.",
                       "Enough planning. Let's write some code. {project} awaits."],
        "absent": ["{days} without any project work. Pick one and start.", "Zero progress in {days}. That changes today."],
        "deadline_soon": ["{project} is due {when}. Plan the remaining work now.", "Deadline {when}: {project}. No delays."],
        "overdue": ["{project} is overdue ({when}). Decide: finish or reschedule."],
        "task_due": ["“{task}” is due {when}. Do it.", "Due {when}: “{task}” ({project})."],
        "daily_session": ["Work session starts now. {project}: {task}.", "Scheduled session. Open {project}."],
        "custom": ["{title}"],
        "start_working": ["Good. Timer's running.", "Focus mode. Next: {task}."],
        "stop_working": ["Session logged for {project}."],
        "task_done": ["Done. Next.", "“{task}” complete. Keep moving."],
        "project_done": ["{project} shipped. Well done. Next target?"],
        "ignored": ["Ignoring me won't finish {project}.", "Reminder ignored. Noted."],
        "new_project": ["New project: {project}. Define the first task now."],
        "idea_captured": ["Idea logged. Turn it into a task when ready."],
        "snoozed": ["Snoozed until {when}. Don't make it a habit."],
        "dismissed": ["Dismissed."],
        "late_night": ["It's late. Sleep, then execute tomorrow."],
        "welcome_back": ["Back. Let's work."],
    },
    "chaotic": {
        "check_in": ["Hi. It's me again. {project}. Do the thing: {task}.", "*taps screen* {project}? Hello? Anyone?",
                     "Random check-in! {project} misses you. I'm only slightly dramatic.",
                     "I sat on {project}'s folder to keep it warm. Your turn: {task}."],
        "chat_digest": ["Chat avalanche! {breakdown}. “{title}” is waving at me. Project it?",
                        "{chats} ({breakdown}) and not one project from them. “{title}”, maybe?"],
        "chat_return": ["You've opened “{title}” in {platform} {visits}. It's basically your roommate now. Make it a project?"],
        "chat_followup": ["“{title}”. {platform}. {when}. You brainstormed it and then ghosted it. Classic.",
                          "Remember “{title}” from {platform}? It remembers you. Make it a project already."],
        "chat_detected": ["Big brain alert: “{title}” in {platform} looks like a PLAN. Shall I grab it?",
                          "I smell a project in {platform}: “{title}” 👃"],
        "chat_imported": ["Yoinked {project} out of the chat. It's real now. No escape.", "{project} lives here now 🐾"],
        "greet_morning": ["Wake up{name}! {project} won't build itself 😼", "Morning! I knocked {project} off the table. Pick it up?"],
        "greet_afternoon": ["Hey! Ready to work on {project}? (Say yes.)", "Psst. {project}. Now. Or I sit on your keyboard."],
        "greet_evening": ["Evening chaos hour: one task on {project}, go!", "Night owl mode? {project} says hi."],
        "greet_empty": ["No projects?! What do you even DO all day?", "Feed me ideas. I'm starving."],
        "all_clear": ["Suspiciously quiet. I'm watching you 👀"],
        "inactive_1": ["{project} called. You didn't answer. {days}.", "It's been {days}. {project} thinks you're ghosting it."],
        "inactive_2": ["{days}. {project} is starting to miss you. Badly.",
                       "Your future PhD self is waiting. Open {project}.", "{days}?! {project} is filing a missing-person report."],
        "absent": ["Do I even live here anymore? {days}!", "{days} of nothing. I've started redecorating with your cables."],
        "deadline_soon": ["{project} is due {when}. Panic optional but encouraged.", "Tick tock 🕰 {project} due {when}."],
        "overdue": ["{project} deadline was {when}. I'm not mad. I'm disappointed. Also mad."],
        "task_due": ["“{task}” is due {when}. Chop chop.", "“{task}” due {when}! *knocks glass off table*"],
        "daily_session": ["WORK TIME. {project}. I've cleared the desk (pushed everything off).", "Daily session! {project} or I yowl."],
        "custom": ["{title}"],
        "start_working": ["Finally! Let's get this done.", "FINALLY. I was about to start without you.", "Yesss. Code go brrr."],
        "stop_working": ["Session over. Treats for both of us."],
        "task_done": ["BOOM. “{task}” destroyed.", "Done! I'd high-five you but paws.", "Another one bites the dust ✨"],
        "project_done": ["{project} COMPLETE! Zoomies! 🎉🎉", "You actually finished {project}?! Legendary."],
        "ignored": ["I see how it is...", "Fine. Ignore the cat. Bold move.", "Noted. Revenge will be served at 3 a.m."],
        "new_project": ["A NEW project? {project}? Ooooh shiny.", "{project}! Can I help? (I can't.)"],
        "idea_captured": ["Idea yoinked and stored 🐾", "Saved before you could forget it. You're welcome."],
        "snoozed": ["Snoozed. I'll be back {when}. Mwahaha."],
        "dismissed": ["Rude. But okay."],
        "late_night": ["zzz... (it's late, human, go to bed)", "Even I sleep. Go to bed."],
        "welcome_back": ["OH you're back. Hi. I wasn't waiting. (I was.)"],
    },
}

# Moods map to animation states in the shell extension.
EVENT_MOOD = {
    "inactive_1": "notification", "inactive_2": "attention", "absent": "attention",
    "deadline_soon": "attention", "overdue": "attention", "task_due": "notification",
    "daily_session": "notification", "custom": "notification",
    "start_working": "happy", "stop_working": "idle", "task_done": "happy", "project_done": "celebrate",
    "ignored": "idle", "new_project": "curious", "idea_captured": "happy", "snoozed": "idle",
    "dismissed": "idle", "late_night": "sleep", "welcome_back": "happy",
    "check_in": "notification", "chat_followup": "notification", "chat_digest": "notification", "chat_return": "notification", "chat_detected": "curious", "chat_imported": "happy",
}

_last = {}


def pick(personality, event, **ctx):
    bank = MESSAGES.get(personality) or MESSAGES["gentle"]
    options = bank.get(event) or MESSAGES["gentle"].get(event) or ["{title}"]
    # avoid repeating the same line twice in a row
    key = (personality, event)
    choices = [o for o in options if o != _last.get(key)] or options
    tmpl = random.choice(choices)
    _last[key] = tmpl
    return render(tmpl, **ctx)


class _Safe(dict):
    def __missing__(self, k):
        return ""


def render(tmpl, **ctx):
    name = ctx.get("name") or ""
    ctx = dict(ctx)
    ctx["name"] = f", {name}" if name and not name.startswith(",") else name
    ctx.setdefault("task", ctx.get("project") and "the next task" or "")
    if not ctx.get("task"):
        ctx["task"] = "the next task"
    out = tmpl.format_map(_Safe(ctx))
    return " ".join(out.split())


def greeting_event(ts):
    h = local(ts).hour
    if 5 <= h < 12:
        return "greet_morning"
    if 12 <= h < 18:
        return "greet_afternoon"
    return "greet_evening"


def greeting_word(ts):
    h = local(ts).hour
    if 5 <= h < 12:
        return "Good morning"
    if 12 <= h < 18:
        return "Good afternoon"
    if 18 <= h < 23:
        return "Good evening"
    return "Hello, night owl"
