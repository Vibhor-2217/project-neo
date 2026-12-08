"""The daily briefing and the weekly summary, drawn from the calendar, tasks, habits, goals, memory of what NEO did, and job applications."""

from datetime import datetime, timedelta
from typing import Callable

from neo.work.when import friendly


def daily_extras(now: datetime, hub, tasks, habits, goals=None) -> tuple[list[str], list[str]]:
    """(screen lines, spoken sentences) to add to the morning briefing: today's agenda, tasks due, habits not yet done."""
    lines, spoken = [], []
    agenda = hub.agenda(now) if hub is not None else []
    upcoming = [e for e in agenda if e.end >= now]
    if upcoming:
        lines.append("Today: " + "; ".join(e.line() for e in upcoming[:5]))
        first = upcoming[0]
        spoken.append(f"You have {len(upcoming)} event{'s' if len(upcoming) != 1 else ''} today. The next is {first.title} at {first.start.strftime('%I:%M %p').lstrip('0')}.")
    overdue = tasks.overdue()
    due = tasks.due_within(1)
    if overdue:
        lines.append("Overdue: " + ", ".join(t.title for t in overdue[:5]))
        spoken.append(f"{len(overdue)} task{'s are' if len(overdue) != 1 else ' is'} overdue, starting with {overdue[0].title}.")
    if due:
        lines.append("Due soon: " + ", ".join(t.title for t in due[:5]))
        spoken.append(f"{due[0].title} is due {friendly(due[0].due_at(), now)}.")
    pending = habits.due_today()
    if pending:
        lines.append("Habits to do today: " + ", ".join(h.name for h in pending))
    return lines, spoken


def weekly_summary(now: datetime, hub, tasks, habits, goals, episodes: list[str], applications: dict | None = None) -> tuple[str, str]:
    """(screen text, spoken text) for the last seven days and the next seven."""
    since = now - timedelta(days=7)
    lines = [f"Your week up to {now.strftime('%A %d %B')}"]
    done = tasks.done_since(since)
    lines.append(f"Tasks finished: {len(done)}" + (" (" + ", ".join(t.title for t in done[:6]) + ")" if done else ""))
    overdue = tasks.overdue()
    if overdue:
        lines.append(f"Still overdue: {len(overdue)} (" + ", ".join(t.title for t in overdue[:4]) + ")")
    for habit in habits.habits:
        recent = sum(1 for d in habit.checkins if datetime.fromisoformat(d) >= since.replace(hour=0, minute=0, second=0))
        lines.append(f"Habit {habit.name}: {recent} {'days' if habit.cadence == 'daily' else 'times'} this week, streak {habits.streak(habit)}")
    for goal in goals.goals:
        lines.append(goals.status(goal))
    if applications:
        lines.append("Job applications: " + ", ".join(f"{n} {s}" for s, n in applications.items()))
    if episodes:
        lines.append(f"NEO helped you {len(episodes)} times this week.")
    ahead = hub.events_between(now, now + timedelta(days=7)) if hub is not None else []
    lines.append(f"Coming up: {len(ahead)} events" + (": " + "; ".join(f"{e.title} {friendly(e.start, now)}" for e in ahead[:5]) if ahead else ""))
    spoken = [f"This week you finished {len(done)} task{'s' if len(done) != 1 else ''}."]
    if overdue:
        spoken.append(f"{len(overdue)} are overdue.")
    best = max(habits.habits, key=habits.streak, default=None)
    if best and habits.streak(best) >= 2:
        spoken.append(f"Your {best.name} streak is {habits.streak(best)}.")
    if ahead:
        spoken.append(f"Next week you have {len(ahead)} events, starting with {ahead[0].title}.")
    return "\n".join(lines), " ".join(spoken)
