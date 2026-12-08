""""What have you done today?": NEO accounts for itself.

The audit log records every request and every action. Reading it back out loud is the opposite of a
black box: you can always ask what NEO did, what it refused, and what failed.
"""

import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

# How each tool is described when counted: (singular, plural), as in "opened 1 folder, opened 3 folders".
_LABELS = {
    "open_folder": ("opened a folder", "opened {n} folders"), "open_file": ("opened a file", "opened {n} files"),
    "list_folder": ("listed a folder", "listed {n} folders"), "read_file": ("read a file", "read {n} files"),
    "find_files": ("searched for files", "searched for files {n} times"),
    "close_folder": ("closed a window", "closed {n} windows"), "open_app": ("started an app", "started {n} apps"),
    "set_timer": ("set a timer", "set {n} timers"), "add_note": ("took a note", "took {n} notes"),
    "remember": ("learned a fact", "learned {n} facts"), "web_search": ("searched the web", "searched the web {n} times"),
    "open_website": ("opened a website", "opened {n} websites"), "set_volume": ("changed the volume", "changed the volume {n} times"),
    "log_application": ("logged a job application", "logged {n} job applications"),
    "update_application": ("updated a job application", "updated {n} job applications"),
    "list_applications": ("listed your applications", "listed your applications {n} times"),
    "resume_match": ("checked your resume against a job", "checked your resume against jobs {n} times"),
    "system_status": ("ran a systems check", "ran {n} systems checks"), "briefing": ("gave a briefing", "gave {n} briefings"),
    "activity_report": ("reported my activity", "reported my activity {n} times"),
    "recall": ("recalled a fact", "recalled facts {n} times"), "forget": ("forgot a fact", "forgot {n} facts"),
    "summarize": ("summarised some text", "summarised text {n} times"), "read_clipboard": ("read the clipboard", "read the clipboard {n} times"),
    "describe_screen": ("looked at the screen", "looked at the screen {n} times"),
    "read_screen_text": ("read the text on the screen", "read the text on the screen {n} times"),
    "explain_screen": ("explained something on the screen", "explained things on the screen {n} times"),
    "read_image_text": ("read the text in a picture", "read the text in {n} pictures"),
    "describe_image": ("described a picture", "described {n} pictures"),
    "set_address": ("learned what to call you", "learned what to call you {n} times"),
    "list_timers": ("listed your timers", "listed your timers {n} times"), "read_notes": ("read your notes", "read your notes {n} times"),
    "battery": ("checked the battery", "checked the battery {n} times"),
}


@dataclass
class Activity:
    requests: int = 0
    actions: Counter = field(default_factory=Counter)
    blocked: int = 0
    errors: int = 0
    cancelled: int = 0
    unsure: int = 0                  # sentences NEO could not make out
    unconfirmed: int = 0             # actions that ran but whose result NEO could not see (see neo/outcome.py)


def read_activity(audit_log: Path, day: date) -> Activity:
    from neo.audit import read_lines
    activity, prefix = Activity(), day.isoformat()
    lines = list(read_lines(Path(audit_log), since=prefix))
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not str(entry.get("ts", "")).startswith(prefix):
            continue
        event = entry.get("event")
        if event == "request":
            activity.requests += 1
        elif event == "tool_ok":
            activity.actions[entry.get("tool", "?")] += 1
        elif event == "policy" and entry.get("verdict") == "deny":
            activity.blocked += 1
        elif event in ("tool_error", "bad_args", "crash"):
            activity.errors += 1
        elif event == "cancelled":
            activity.cancelled += 1
        elif event == "low_confidence":
            activity.unsure += 1
        elif event == "tool_unconfirmed":
            activity.unconfirmed += 1
    return activity


def describe_activity(activity: Activity) -> tuple[str, str]:
    if not activity.requests:
        message = "I haven't done anything yet today."
        return message, message
    done = []
    for tool, count in activity.actions.most_common():
        singular, plural = _LABELS.get(tool, (f"ran {tool}", f"ran {tool} {{n}} times"))
        done.append(singular if count == 1 else plural.format(n=count))
    lines = [f"Requests today: {activity.requests}"]
    lines += [f"- {item}" for item in done] or ["- no actions yet"]
    for label, count in (("blocked for safety", activity.blocked), ("failed", activity.errors),
                         ("tried but not confirmed on screen", activity.unconfirmed),
                         ("cancelled by you", activity.cancelled), ("not understood", activity.unsure)):
        if count:
            lines.append(f"- {count} {label}")
    spoken = f"Today I handled {activity.requests} request{'s' if activity.requests != 1 else ''}."
    if done:
        spoken += " I " + ", ".join(done[:2]) + "."
    if activity.blocked:
        spoken += f" {activity.blocked} {'was' if activity.blocked == 1 else 'were'} blocked for safety."
    if activity.errors:
        spoken += f" {activity.errors} failed."
    if activity.unconfirmed:
        spoken += f" {activity.unconfirmed} I tried but could not confirm."
    return "\n".join(lines), spoken
