""""What did I do this week": a report built only from the day journal (what you asked, what NEO did, what it opened) and your task
list, never guessed by a language model.

Reads: data/journal/ (the last seven days, through neo.journal.DayJournal) and the tasks finished in that time.
Writes: nothing.
"""

from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

_FRIENDLY = {"open_folder": "folders opened", "open_file": "files opened", "read_file": "files read", "list_folder": "folders listed",
             "set_timer": "timers and reminders", "add_note": "notes taken", "play_video": "videos played", "media_control": "music controls",
             "web_search": "web searches", "open_website": "websites opened", "screenshot": "screenshots", "write_document": "pieces written",
             "draft_email": "email drafts", "task_add": "tasks added", "task_done": "tasks finished", "set_volume": "volume changes",
             "window_action": "window moves", "summarize": "summaries", "summarise_page": "pages summarised", "weather": "weather checks"}


def week_report(turns: list[dict], done_tasks: list[str], now: datetime) -> tuple[str, str]:
    """(shown, spoken) for the seven days up to `now`."""
    said = [t for t in turns if t.get("said")]
    if not said:
        text = "I have nothing in my journal for the last seven days, so I can't say what you did. (Is the journal switched off?)"
        return text, text
    days = Counter(datetime.fromtimestamp(t["t"]).strftime("%A") for t in said)
    done = [d for t in said for d in t.get("did", []) if d.get("result") == "done"]
    actions = Counter(d.get("tool", "") for d in done)
    opened = Counter(Path(str(d.get("target", ""))).name for d in done if d.get("tool") in ("open_folder", "open_file", "read_file") and d.get("target"))
    apps = Counter(t["front"].split(":", 1)[0] for t in said if t.get("front"))
    refused = sum(1 for t in said if t.get("kind") == "refused")
    start = now - timedelta(days=7)
    lines = [f"Your week ({start:%d %b} to {now:%d %b}), from my journal:",
             f"- You talked to me {len(said)} times on {len(days)} day{'s' if len(days) != 1 else ''}; busiest: "
             + ", ".join(f"{d} ({n})" for d, n in days.most_common(3))]
    if actions:
        lines.append("- What I did: " + ", ".join(f"{n} {_FRIENDLY.get(tool, tool.replace('_', ' '))}" for tool, n in actions.most_common(8)))
    if opened:
        lines.append("- Opened most: " + ", ".join(f"{name} ({n})" for name, n in opened.most_common(5)))
    if apps:
        lines.append("- Windows in front when you spoke to me: " + ", ".join(f"{a} ({n})" for a, n in apps.most_common(5)))
    if done_tasks:
        lines.append(f"- Tasks finished: {len(done_tasks)} ({', '.join(done_tasks[:5])}{'...' if len(done_tasks) > 5 else ''})")
    if refused:
        lines.append(f"- Things I refused or could not do: {refused}")
    top = actions.most_common(1)
    spoken = (f"This week you talked to me {len(said)} times on {len(days)} day{'s' if len(days) != 1 else ''}, most on {days.most_common(1)[0][0]}."
              + (f" Mostly {_FRIENDLY.get(top[0][0], top[0][0].replace('_', ' '))}." if top else "")
              + (f" You finished {len(done_tasks)} task{'s' if len(done_tasks) != 1 else ''}." if done_tasks else "")
              + " The details are on your screen.")
    return "\n".join(lines), spoken
