"""What the chat model is told about NEO itself, so it stops guessing.

Without this, the local model invents NEO's abilities ("I don't have the ability to interact with files") and its history ("No, I
didn't open it" right after NEO opened the folder). Two short, true texts are handed to it as background for every chat reply:

  * `abilities(...)`: what NEO can and cannot do, and where your voice and data go. Built from the real allowlist.
  * `SessionJournal`: what NEO did in this session, from its own record: actions confirmed on screen, actions it could not confirm,
    and requests it refused. Plus the windows NEO opened that are still open, and the folder last listed.

Reads: the allowed app names, the orchestrator's own state. Writes: nothing to disk (the journal lives in memory, for this session;
the lasting record is the audit log).
"""

import time
from collections import deque
from pathlib import Path

MAX_ENTRIES = 12

_VERBS = {
    "open_folder": "opened the folder {path}", "open_file": "opened the file {path}", "close_folder": "closed the window for {path}",
    "close_file": "closed the window for {path}", "list_folder": "listed the folder {path}", "read_file": "read the file {path}",
    "find_files": "searched for files", "open_app": "started {app}", "close_app": "closed {app}", "set_timer": "set a {kind}",
    "add_note": "took a note", "read_notes": "read your notes", "clear_notes": "cleared your notes", "set_volume": "changed the volume",
    "open_website": "opened {site}", "web_search": "searched the web for {query}", "remember": "remembered a fact",
    "battery": "read the battery level", "system_status": "ran a systems check", "screenshot": "took a screenshot",
}


def _describe(tool: str, args: dict) -> str:
    shown = {k: (Path(str(v)).name or str(v)) if k == "path" else v for k, v in args.items()}
    template = _VERBS.get(tool, f"ran {tool}")
    try:
        return template.format_map({**{"path": "", "app": "", "kind": "timer", "site": "", "query": ""}, **shown}).strip()
    except (KeyError, ValueError):
        return f"ran {tool}"


def _target(args: dict) -> str:
    for key in ("path", "app", "site", "query"):
        if args.get(key):
            return Path(str(args[key])).name if key == "path" else str(args[key])
    return ""


class SessionJournal:
    """The last few things NEO did or refused in this session, in plain words, with the time."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.entries: deque[str] = deque(maxlen=MAX_ENTRIES)
        self.names: set[str] = set()              # names of things NEO really acted on: a reply may mention them truthfully
        self.turn: list[dict] = []                # what happened during the current turn, for the lasting day journal (neo/journal.py)

    def _record(self, tool: str, args: dict, result: str, verified=None) -> None:
        self.turn.append({"tool": tool, "target": _target(args), "result": result, "verified": verified,
                          "text": _describe(tool, args)})

    def _add(self, text: str) -> None:
        self.entries.append(f"{time.strftime('%H:%M', time.localtime(self.clock()))} {text}")

    def done(self, tool: str, args: dict, verified: bool | None) -> None:
        how = " (seen on screen)" if verified else ""
        self._add(_describe(tool, args) + how)
        self._record(tool, args, "done", verified)
        for key in ("path", "app", "site"):
            if args.get(key):
                self.names.add(Path(str(args[key])).name.lower() if key == "path" else str(args[key]).lower())

    def unconfirmed(self, tool: str, args: dict) -> None:
        self._add(f"tried but could NOT confirm: {_describe(tool, args)}")
        self._record(tool, args, "unconfirmed", False)

    def refused(self, tool: str, args: dict, reason: str) -> None:
        self._add(f"refused a request ({tool} {_target(args)}): {reason}")
        self._record(tool, args, "refused")

    def cancelled(self, tool: str, args: dict) -> None:
        self._add(f"asked first, the user said no, nothing done ({tool} {_target(args)})")
        self._record(tool, args, "cancelled")

    def clear(self) -> None:
        self.entries.clear()
        self.names.clear()
        self.turn.clear()


def abilities(apps) -> str:
    names = ", ".join(sorted(set(apps))) or "none"
    return ("True facts about NEO, for when the user asks about you: "
            "NEO can list, open, read and find files and folders anywhere on this laptop (except keys and saved passwords), and "
            "change files (copy, move, rename, delete) only in Desktop, Documents and Downloads, only when asked; start these apps: "
            f"{names}; open the websites on its list and search the web; set timers, reminders and alarms; take and read notes; "
            "change the volume; read the battery and system status; remember what the user tells it; track job applications; and read "
            "the screen when the user says yes. The user gets these done by saying the command, for example 'open project neo'; in "
            "this chat you run nothing yourself. NEO cannot send email, click inside web pages, shut the computer down, or change its "
            "own permissions. Speech is recognised on this laptop and the voice is never sent to the internet; memory and notes stay "
            "on this laptop; only web searches and websites the user asks for go online.")


def session_summary(journal: SessionJournal, opened=(), last_folder: str | None = None) -> str:
    lines = list(journal.entries)
    still_open = [Path(e.path).name for e in opened]
    parts = ["What NEO did in this session, from its own record (if something is not here, NEO did not do it this session): "
             + ("; ".join(lines) if lines else "nothing yet") + "."]
    if still_open:
        parts.append("Windows NEO opened that are still open: " + ", ".join(still_open) + ".")
    if last_folder:
        parts.append(f"The folder listed or opened last: {Path(last_folder).name}.")
    return " ".join(parts)
