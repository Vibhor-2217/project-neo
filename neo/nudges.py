"""NEO brings up your open tasks by itself, on the owner's schedule (decision of 28 Nov 2026).

When:
  * at the first talk of the day (the first time you speak to NEO after 5 am), added to the end of its answer
  * when NEO is running and you have not spoken to it for more than 1 hour, as a short spoken question
  * then again at most every 6 hours (no mention of either kind sooner than 6 hours after the last one)
Safeguards added on top of the owner's schedule:
  * idle mentions only between 8 am and 10 pm; never in standby, never while NEO is busy or speaking (the assistant loop checks that)
  * only tasks that already existed before the current turn (a task you just added is not read back to you)
  * always a question ("Want the list?"); "not now" silences it for the rest of the day; "stop making suggestions" stops it entirely
  * nothing is said when there is nothing open

Reads: open tasks (data/todo.json), the suggestions switch (data/suggestions.json). Writes: data/nudges.json (when it last spoke up,
which day it is silenced), one "nudge" line in the day journal and in the audit log each time it speaks up.
"""

import json
import time
from datetime import datetime, timedelta
from pathlib import Path

DAY_STARTS_HOUR = 5
IDLE_MINUTES = 60
EVERY_HOURS = 6
QUIET_BEFORE_HOUR, QUIET_FROM_HOUR = 8, 22
NAMED = 3


class TaskNudger:
    def __init__(self, path: Path | None, open_tasks, suggestions=None, clock=None, audit=None, journal=None):
        self.path = Path(path) if path else None
        self.open_tasks = open_tasks              # () -> list of open Task (neo/work/todo.py)
        self.suggestions = suggestions
        self.clock = clock                        # None: the real time
        self.audit = audit
        self.journal = journal
        self.last_spoke = self.now()              # NEO has just started: idle time counts from now
        self._before_turn: set[str] = set()

    def now(self) -> float:
        return (self.clock or time.time)()

    # ------------------------------------------------------------------ state kept between starts
    def _state(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8")) if self.path else {}
        except (OSError, ValueError):
            return {}

    def _save(self, **changes) -> None:
        if self.path is None:
            return
        state = {**self._state(), **changes}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(state), encoding="utf-8")

    @staticmethod
    def _day(stamp: float) -> str:
        """The "day" starts at 5 am: a talk at 2 am still belongs to the day before."""
        return (datetime.fromtimestamp(stamp) - timedelta(hours=DAY_STARTS_HOUR)).strftime("%Y-%m-%d")

    def silence_today(self) -> None:
        self._save(silenced_day=self._day(self.now()))
        if self.audit is not None:
            self.audit.record("nudge_silenced", day=self._day(self.now()))

    # ------------------------------------------------------------------ the rules
    def _allowed(self, now: float) -> bool:
        if self.suggestions is not None and not self.suggestions.on:
            return False
        state = self._state()
        if state.get("silenced_day") == self._day(now):
            return False
        return now - float(state.get("last_mention", 0)) >= EVERY_HOURS * 3600

    def _tasks(self, only: set[str] | None = None) -> list:
        tasks = list(self.open_tasks())
        return [t for t in tasks if only is None or t.id in only]

    def _wording(self, tasks: list, now: float) -> str:
        moment = datetime.fromtimestamp(now)
        def urgency(task):
            due = task.due_at() if task.due else None
            return 0 if due and task.deadline() < moment else 1 if due and due.date() == moment.date() else 2
        tasks = sorted(tasks, key=urgency)
        named = []
        for task in tasks[:NAMED]:
            tag = {0: " (overdue)", 1: " (due today)", 2: ""}[urgency(task)]
            named.append(f"{task.title}{tag}")
        more = f", and {len(tasks) - NAMED} more" if len(tasks) > NAMED else ""
        count = f"{len(tasks)} open task{'s' if len(tasks) != 1 else ''}"
        return f"By the way, you have {count}: {'; '.join(named)}{more}. Want the list? Say not now and I won't bring them up again today."

    def _spoke_up(self, kind: str, text: str, now: float) -> None:
        self._save(last_mention=now)
        if self.audit is not None:
            self.audit.record("nudge", kind=kind)
        if self.journal is not None:
            try:
                self.journal.event("nudge", text)
            except OSError:
                pass

    # ------------------------------------------------------------------ the two moments
    def turn_starting(self) -> None:
        """Called before the owner's turn is answered: remember which tasks already existed."""
        try:
            self._before_turn = {t.id for t in self.open_tasks()}
        except Exception:
            self._before_turn = set()

    def after_owner_turn(self, can_show: bool = True) -> str | None:
        """The owner just spoke. Returns the first-talk-of-the-day mention to add to the answer, or None. With `can_show` False
        (NEO says nothing to "okay"), only the idle clock is reset and the first talk is kept for the next real answer."""
        now = self.now()
        self.last_spoke = now
        if not can_show:
            return None
        today = self._day(now)
        if self._state().get("first_talk_day") == today:
            return None
        self._save(first_talk_day=today)                  # the first talk is used up, whether or not there is something to say
        if not self._allowed(now):
            return None
        tasks = self._tasks(self._before_turn)
        if not tasks:
            return None
        text = self._wording(tasks, now)
        self._spoke_up("first_talk", text, now)
        return text

    def idle_check(self) -> str | None:
        """Called by the assistant loop while NEO is idle. Returns what to say, or None."""
        now = self.now()
        hour = datetime.fromtimestamp(now).hour
        if not QUIET_BEFORE_HOUR <= hour < QUIET_FROM_HOUR:
            return None
        if now - self.last_spoke < IDLE_MINUTES * 60 or not self._allowed(now):
            return None
        tasks = self._tasks()
        if not tasks:
            return None
        text = self._wording(tasks, now)
        self._spoke_up("idle", text, now)
        return text
