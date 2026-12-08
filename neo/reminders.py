"""Announcing timers, alarms and reminders that are due, and keeping a record that they were given.

Used by the assistant loop (neo/assistant.py) and by the G3 scenario runner, so both behave the same.
Reads: the scheduler (data/timers.json). Writes: removes the due timers from it, and adds one "reminder" line per announcement to the
day journal (data/journal/), so "what did you remind me about yesterday" has a true answer.
"""


def wording(timer) -> str:
    if timer.kind == "reminder" and timer.label:
        return f"Reminder: {timer.label}."
    if timer.kind == "alarm":
        return f"Your alarm for {timer.label} is going off." if timer.label else "Your alarm is going off."
    return "Your timer is done."


def announce_due(scheduler, journal=None) -> list[str]:
    """The sentences to say for every timer that is due now (each is removed from the scheduler and written to the journal)."""
    messages = []
    for timer in scheduler.pop_due():
        message = wording(timer)
        messages.append(message)
        if journal is not None:
            try:
                journal.event("reminder" if timer.kind == "reminder" else timer.kind, message.rstrip(".").replace("Reminder: ", ""))
            except OSError:
                pass                                   # a full disk must not stop NEO from speaking the reminder
    return messages
