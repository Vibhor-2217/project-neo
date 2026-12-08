"""Calendars: read your real one, keep NEO's own, find free time, and propose meetings (never create without your yes).

* `IcsCalendar` reads a calendar file you exported (.ics) from Google, Outlook or Apple: nothing to sign in to.
* `GoogleCalendar` reads Google Calendar READ-ONLY through its API, after you sign in once (you do the sign-in in your browser).
* `LocalCalendar` is NEO's own calendar (data/calendar.json): the only one NEO may add to, and only on your yes. It can export an
  .ics file so you can import the event into your real calendar.
"""

import json
import re
import urllib.parse
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable


@dataclass
class Event:
    title: str
    start: datetime
    end: datetime
    location: str = ""
    attendees: list[str] = field(default_factory=list)
    notes: str = ""
    source: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])

    def overlaps(self, other: "Event") -> bool:
        return self.start < other.end and other.start < self.end

    def line(self, now: datetime | None = None) -> str:
        when = "all day" if (self.end - self.start) >= timedelta(hours=23) and self.start.hour == 0 else self.start.strftime("%I:%M %p").lstrip("0")
        return f"{when}: {self.title}" + (f" ({self.location})" if self.location else "")


# ---- reading .ics -------------------------------------------------------------------------------------------------------------

def _unfold(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines


def _ics_time(value: str, params: str, local: timezone | None) -> tuple[datetime, bool]:
    """(moment, is a whole day). Times in UTC (ending in Z) are converted to this computer's time zone."""
    value = value.strip()
    if re.fullmatch(r"\d{8}", value):
        return datetime.strptime(value, "%Y%m%d"), True
    stamp = datetime.strptime(value.rstrip("Z"), "%Y%m%dT%H%M%S")
    if value.endswith("Z"):
        return stamp.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None), False
    return stamp, False


def _unescape(text: str) -> str:
    return text.replace("\\n", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")


def parse_ics(text: str, source: str = "calendar file") -> list[Event]:
    events, current = [], None
    for line in _unfold(text):
        if line == "BEGIN:VEVENT":
            current = {}
        elif line == "END:VEVENT" and current is not None:
            if "DTSTART" in current:
                try:
                    start, whole = _ics_time(current["DTSTART"][1], current["DTSTART"][0], None)
                    if "DTEND" in current:
                        end, _ = _ics_time(current["DTEND"][1], current["DTEND"][0], None)
                    else:
                        end = start + (timedelta(days=1) if whole else timedelta(hours=1))
                except ValueError:                          # one bad event must not hide the rest of the calendar
                    current = None
                    continue
                event = Event(_unescape(current.get("SUMMARY", ("", "(no title)"))[1]), start, end, _unescape(current.get("LOCATION", ("", ""))[1]),
                              [m.group(1) for m in re.finditer(r"mailto:([^\s;]+)", current.get("ATTENDEE", ("", ""))[1], re.I)], source=source)
                events.append(event)
                rule = current.get("RRULE", ("", ""))[1]
                events.extend(_repeats(event, rule))
            current = None
        elif current is not None and ":" in line:
            name, _, value = line.partition(":")
            key, _, params = name.partition(";")
            current.setdefault(key.upper(), (params, value))
    return events


def _repeats(event: Event, rule: str, horizon_days: int = 120) -> list[Event]:
    """The next few occurrences of a simple daily, weekly or monthly repeat (enough for "what's on this week")."""
    found = dict(p.split("=", 1) for p in rule.split(";") if "=" in p)
    step = {"DAILY": timedelta(days=1), "WEEKLY": timedelta(weeks=1)}.get(found.get("FREQ", ""))
    if step is None:
        return []
    interval = int(found.get("INTERVAL", 1))
    count = min(int(found.get("COUNT", 400)), 400)
    out, k = [], 1
    until = None
    if "UNTIL" in found:
        try:
            until = _ics_time(found["UNTIL"], "", None)[0]
        except ValueError:
            until = None
    while k < count and k * interval * step.days < horizon_days:
        shift = step * interval * k
        if until and event.start + shift > until:
            break
        out.append(Event(event.title, event.start + shift, event.end + shift, event.location, event.attendees, event.notes, event.source))
        k += 1
    return out


def attendee_address(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9._%+'-]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+", value.strip(" ")):
        raise ValueError("An attendee must be a plain email address.")
    return value.strip(" ")


def to_ics(events: list[Event], name: str = "NEO") -> str:
    def stamp(moment: datetime) -> str:
        return moment.strftime("%Y%m%dT%H%M%S")

    def esc(text: str) -> str:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")

    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:-//{esc(name)}//EN"]
    for e in events:
        lines += ["BEGIN:VEVENT", f"UID:{esc(e.id)}@neo", f"DTSTAMP:{stamp(datetime.now())}", f"DTSTART:{stamp(e.start)}", f"DTEND:{stamp(e.end)}", f"SUMMARY:{esc(e.title)}"]
        if e.location:
            lines.append(f"LOCATION:{esc(e.location)}")
        lines += [f"ATTENDEE:mailto:{attendee_address(a)}" for a in e.attendees]
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


class IcsCalendar:
    def __init__(self, path: Path):
        self.path = Path(path)

    def events(self) -> list[Event]:
        try:
            return parse_ics(self.path.read_text(encoding="utf-8", errors="ignore"), f"{self.path.name}")
        except OSError:
            return []


class RemoteIcsCalendar:
    """Read-only Google/Outlook/Apple private .ics calendar feed. The URL is kept in Windows Credential Manager,
    never in plaintext files, and cached in memory for 5 minutes so briefings stay fast."""

    def __init__(self, get_url: Callable[[], str | None], fetch: Callable[[str], str] | None = None, ttl_s: float = 300.0):
        self._get_url = get_url
        self._fetch = fetch
        self._ttl_s = ttl_s
        self._cached: list[Event] = []
        self._fetched_at: float = 0.0

    def _download(self, url: str) -> str:
        if self._fetch is not None:
            return self._fetch(url)
        import urllib.request
        req = urllib.request.Request(url, headers={"User-Agent": "NEO-local-assistant"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.read().decode("utf-8", errors="ignore")

    def events(self) -> list[Event]:
        import time as _time
        now = _time.monotonic()
        if self._cached and now - self._fetched_at < self._ttl_s:
            return list(self._cached)
        try:
            url = self._get_url()
            if not url or not str(url).startswith(("https://", "http://")):
                return []
            parsed = parse_ics(self._download(str(url)), "online calendar")
            self._cached, self._fetched_at = parsed, now
            return list(parsed)
        except Exception:
            return list(self._cached)


class LocalCalendar:
    """NEO's own calendar. Adding needs the user's yes (the tool is medium risk); export lets them copy events into their real one."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else None
        self._events: list[Event] = []
        if self.path:
            self._load()

    def events(self) -> list[Event]:
        return list(self._events)

    def add(self, event: Event) -> Event:
        event.source = "NEO calendar"
        self._events.append(event)
        self._save()
        return event

    def remove(self, key: str) -> Event | None:
        found = next((e for e in self._events if key in (e.id, e.title)), None)
        if found:
            self._events.remove(found)
            self._save()
        return found

    def export(self, path: Path) -> Path:
        path.write_text(to_ics(self._events), encoding="utf-8")
        return path

    def _save(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps([{**asdict(e), "start": e.start.isoformat(), "end": e.end.isoformat()} for e in self._events]), encoding="utf-8")

    def _load(self) -> None:
        try:
            for raw in json.loads(self.path.read_text(encoding="utf-8")):
                raw["start"], raw["end"] = datetime.fromisoformat(raw["start"]), datetime.fromisoformat(raw["end"])
                self._events.append(Event(**raw))
        except (OSError, ValueError, TypeError, KeyError):
            self._events = []


# ---- Google Calendar, read-only ---------------------------------------------------------------------------------------------------

GOOGLE_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
GOOGLE_EVENTS = "https://www.googleapis.com/calendar/v3/calendars/primary/events"


class GoogleCalendar:
    """Reads the primary calendar with a read-only access token kept in the Credential Manager. `get(url, headers)` returns parsed JSON."""

    def __init__(self, token: Callable[[], str | None], get: Callable[[str, dict], dict]):
        self.token, self.get = token, get

    def events_between(self, start: datetime, end: datetime) -> list[Event]:
        token = self.token()
        if not token:
            return []
        params = urllib.parse.urlencode({"timeMin": start.astimezone().isoformat(), "timeMax": end.astimezone().isoformat(), "singleEvents": "true",
                                         "orderBy": "startTime", "maxResults": "50"})
        data = self.get(f"{GOOGLE_EVENTS}?{params}", {"Authorization": f"Bearer {token}"})
        out = []
        for item in data.get("items", []):
            when, until = item.get("start", {}), item.get("end", {})
            try:
                s = datetime.fromisoformat((when.get("dateTime") or when.get("date")).replace("Z", "+00:00"))
                e = datetime.fromisoformat((until.get("dateTime") or until.get("date")).replace("Z", "+00:00"))
            except (AttributeError, ValueError):
                continue
            out.append(Event(item.get("summary", "(no title)"), s.astimezone().replace(tzinfo=None) if s.tzinfo else s,
                             e.astimezone().replace(tzinfo=None) if e.tzinfo else e, item.get("location", ""),
                             [a.get("email", "") for a in item.get("attendees", [])], source="Google Calendar"))
        return out


# ---- bringing calendars together ------------------------------------------------------------------------------------------------------

class CalendarHub:
    def __init__(self, sources: list, google: GoogleCalendar | None = None):
        self.sources, self.google = sources, google

    def events_between(self, start: datetime, end: datetime) -> list[Event]:
        found = [e for src in self.sources for e in src.events() if e.start < end and e.end > start]
        if self.google is not None:
            try:
                found += self.google.events_between(start, end)
            except Exception:
                pass
        return sorted(found, key=lambda e: e.start)

    def agenda(self, day: datetime) -> list[Event]:
        start = day.replace(hour=0, minute=0, second=0, microsecond=0)
        return self.events_between(start, start + timedelta(days=1))

    def conflicts(self, proposed: Event) -> list[Event]:
        return [e for e in self.events_between(proposed.start - timedelta(hours=1), proposed.end + timedelta(hours=1)) if e.overlaps(proposed)]

    def free_slots(self, minutes: int, after: datetime, days: int = 5, day_start: int = 9, day_end: int = 18, limit: int = 5) -> list[tuple[datetime, datetime]]:
        """Gaps of at least `minutes` inside working hours on weekdays, starting from `after`."""
        slots: list[tuple[datetime, datetime]] = []
        length = timedelta(minutes=minutes)
        for offset in range(days + 7):
            day = (after + timedelta(days=offset)).replace(hour=0, minute=0, second=0, microsecond=0)
            if day.weekday() >= 5:
                continue
            cursor = max(day.replace(hour=day_start), after.replace(second=0, microsecond=0) + timedelta(minutes=(15 - after.minute % 15) % 15))
            stop = day.replace(hour=day_end)
            for busy in self.agenda(day):
                if busy.end <= cursor:
                    continue
                if busy.start - cursor >= length and cursor + length <= stop:
                    slots.append((cursor, cursor + length))
                cursor = max(cursor, busy.end)
            if stop - cursor >= length and cursor < stop:
                slots.append((cursor, cursor + length))
            if len(slots) >= limit:
                break
        return slots[:limit]
