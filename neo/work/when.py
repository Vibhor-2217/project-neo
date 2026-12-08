"""Dates and times as people say them: "tomorrow", "friday", "next monday", "in 3 days", "12 december", "9am", "tomorrow at 5 pm"."""

import re
from datetime import datetime, timedelta

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
_TIME = re.compile(r"\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)\b|\b(?:at\s+)?(\d{1,2}):(\d{2})\b|\bnoon\b|\bmidnight\b", re.I)


def parse_time(text: str) -> tuple[int, int] | None:
    found = _TIME.search(text)
    if not found:
        return None
    if found.group(0).lower() == "noon":
        return 12, 0
    if found.group(0).lower() == "midnight":
        return 0, 0
    if found.group(1):
        hour, minute, ampm = int(found.group(1)), int(found.group(2) or 0), found.group(3).lower().replace(".", "")
        if not 1 <= hour <= 12:
            return None
        hour = (hour % 12) + (12 if ampm == "pm" else 0)
    else:
        hour, minute = int(found.group(4)), int(found.group(5))
    return (hour, minute) if 0 <= hour <= 23 and 0 <= minute <= 59 else None


def parse_date(text: str, now: datetime) -> datetime | None:
    """A date at midnight, or None. Words like "friday" mean the next one that is not today; "next friday" the one after."""
    low = text.lower()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if re.search(r"\bday after tomorrow\b", low):
        return today + timedelta(days=2)
    if re.search(r"\btomorrow\b", low):
        return today + timedelta(days=1)
    if re.search(r"\b(?:today|tonight)\b", low):
        return today
    found = re.search(r"\bin (\d+|a|one|two|three|four|five|six|seven|ten) (day|days|week|weeks)\b", low)
    if found:
        n = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "ten": 10}.get(found.group(1)) or int(found.group(1))
        return today + timedelta(days=n * (7 if found.group(2).startswith("week") else 1))
    if re.search(r"\bnext week\b", low):
        return today + timedelta(days=7)
    found = re.search(r"\b(next |this |on )?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", low)
    if found:
        ahead = (DAYS.index(found.group(2)) - today.weekday()) % 7 or 7
        if (found.group(1) or "").strip() == "next":
            ahead += 7                                    # "next friday" is the one after the coming friday
        return today + timedelta(days=ahead)
    month = "|".join(m[:3] + r"[a-z]*" for m in MONTHS)
    found = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({month})\b(?:\s+(\d{{4}}))?|\b({month})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(\d{{4}}))?", low)
    if found:
        day = int(found.group(1) or found.group(5))
        name = (found.group(2) or found.group(4))[:3]
        year = int(found.group(3) or found.group(6) or today.year)
        month_number = next(i for i, m in enumerate(MONTHS, 1) if m.startswith(name))
        try:
            date = today.replace(year=year, month=month_number, day=day)
        except ValueError:
            return None
        if not (found.group(3) or found.group(6)) and date < today:
            date = date.replace(year=year + 1)
        return date
    found = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", low)
    if found:
        try:
            return today.replace(year=int(found.group(1)), month=int(found.group(2)), day=int(found.group(3)))
        except ValueError:
            return None
    return None


def parse_when(text: str, now: datetime) -> datetime | None:
    """A date and optionally a time out of a phrase. With a time but no date, the next time that hour comes round."""
    date, clock = parse_date(text, now), parse_time(text)
    if date is None and clock is None:
        return None
    if date is None:
        date = now.replace(hour=0, minute=0, second=0, microsecond=0)
        result = date.replace(hour=clock[0], minute=clock[1])
        return result if result > now else result + timedelta(days=1)
    return date.replace(hour=clock[0], minute=clock[1]) if clock else date


def friendly(moment: datetime, now: datetime) -> str:
    """"today at 5:00 PM", "tomorrow", "Friday 4 December"."""
    day = moment.date() - now.date()
    clock = "" if (moment.hour, moment.minute) == (0, 0) else f" at {moment.strftime('%I:%M %p').lstrip('0')}"
    if day.days == 0:
        return "today" + clock
    if day.days == 1:
        return "tomorrow" + clock
    if 1 < day.days < 7:
        return moment.strftime("%A") + clock
    return f"{moment.strftime('%A')} {moment.day} {moment.strftime('%B')}" + clock
