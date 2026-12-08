"""NEO's manner: a greeting that fits the time of day, and how it addresses you."""

from datetime import datetime


def part_of_day(now: datetime) -> str:
    if 5 <= now.hour < 12:
        return "morning"
    if 12 <= now.hour < 17:
        return "afternoon"
    if 17 <= now.hour < 22:
        return "evening"
    return "night"


# How NEO sounds. Each mood is a small change of pitch and speed (SAPI scale -10..10) so the voice carries feeling:
# bright when things go well, soft and slower when apologising, playful for a joke.
MOODS = {
    "happy": {"pitch": 3, "rate": 1},
    "playful": {"pitch": 4, "rate": 2},
    "sympathetic": {"pitch": -2, "rate": -2},
    "apologetic": {"pitch": -1, "rate": -1},
}

_APOLOGETIC = ("sorry", "error", "i couldn't", "i can't", "i don't", "i didn't", "blocked", "i'm not sure", "i am not sure",
               "couldn't", "cannot", "can't see", "not on my")


def infer_mood(text: str) -> str:
    """A mood for an answer that did not state one: trouble sounds apologetic, everything else neutral."""
    low = text.strip().lower()
    return "apologetic" if low.startswith(_APOLOGETIC) else ""


def startup_report(now: datetime, address: str | None, status, hands_free: bool = True) -> str:
    """What NEO says when it comes online: a greeting and the result of a real systems check."""
    parts = [greeting(now, address), "NEO online."]
    parts.append("Attention: " + "; ".join(status.issues) + "." if status.issues else "All systems nominal.")
    parts.append("Say Hey NEO." if hands_free else "Press Enter to talk.")
    return " ".join(parts)


def greeting(now: datetime, address: str | None = None) -> str:
    part = part_of_day(now)
    salutation = "Good evening" if part == "night" and now.hour < 5 else f"Good {part}"
    return f"{salutation}, {address}." if address else f"{salutation}."
