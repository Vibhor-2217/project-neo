"""Standout personal-assistant abilities (V2, zero new dependencies, 100% local except explicit research):

* Habit & streak tracker (data/habit_streaks.json, atomic writes)
* Quick expense / spending tracker (data/expenses.json, auto-categorised, atomic writes)
* Smart day planner & "what should I work on next?" prioritiser
* Personal CRM dossier ("what do I know about <person>?", "who do I need to follow up with?")
* Instant research brief ("research <topic>"): fetches a clean Wikipedia summary (logged in the privacy ledger)
  and saves a readable brief to Documents/NEO Drafts.
"""

from __future__ import annotations

import json
import math
import re
import tempfile
import urllib.parse
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

from neo.core.atomic import keep_damaged, write_text_atomic

CATEGORIES = {
    "food": ("lunch", "dinner", "breakfast", "coffee", "tea", "snack", "food", "groceries", "grocery", "swiggy", "zomato", "restaurant", "cafe", "milk", "fruits", "vegetables"),
    "transport": ("uber", "ola", "cab", "taxi", "metro", "bus", "train", "flight", "fuel", "petrol", "diesel", "parking", "toll", "auto", "rapido"),
    "bills": ("rent", "electricity", "water", "wifi", "internet", "broadband", "phone", "recharge", "bill", "gas", "maintenance"),
    "shopping": ("amazon", "flipkart", "clothes", "shoes", "shirt", "laptop", "book", "books", "order", "gift", "shopping"),
    "health": ("medicine", "doctor", "pharmacy", "gym", "hospital", "dentist", "clinic", "health", "vitamins"),
    "subscriptions": ("netflix", "spotify", "youtube", "prime", "icloud", "chatgpt", "copilot", "subscription", "plan"),
}


def categorise_expense(item: str) -> str:
    low = item.lower()
    for cat, words in CATEGORIES.items():
        if any(re.search(rf"\b{re.escape(w)}\b", low) for w in words):
            return cat
    return "other"


class HabitTracker:
    def __init__(self, path: Path, today: Callable[[], date] = date.today):
        self.path = Path(path)
        self._today = today

    def _load(self) -> dict[str, list[str]]:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            keep_damaged(self.path)
            return {}

    def _save(self, data: dict[str, list[str]]) -> None:
        write_text_atomic(self.path, json.dumps(data, indent=2, sort_keys=True))

    def _streak(self, days: list[str], ref: date) -> int:
        seen = set(days)
        cursor = ref if ref.isoformat() in seen else (ref - timedelta(days=1))
        count = 0
        while cursor.isoformat() in seen:
            count += 1
            cursor -= timedelta(days=1)
        return count

    def log(self, name: str) -> tuple[str, str]:
        clean = re.sub(r"\s+", " ", str(name)).strip(" .").lower()[:60]
        if not clean:
            return "Which habit did you complete?", "Which habit did you complete?"
        data = self._load()
        today_s = self._today().isoformat()
        days = sorted(set(data.get(clean, [])))
        already = today_s in days
        if not already:
            days.append(today_s)
            data[clean] = days
            self._save(data)
        streak = self._streak(days, self._today())
        if already:
            msg = f"You already logged '{clean}' today (current streak: {streak} day{'s' if streak != 1 else ''})."
            return msg, msg
        note = " Great consistency!" if streak >= 3 else ""
        msg = f"Logged '{clean}' for today. Streak: {streak} day{'s' if streak != 1 else ''}.{note}"
        return msg, msg

    def summary(self) -> tuple[str, str]:
        data = self._load()
        if not data:
            msg = "You haven't logged any habits yet. Say: I did my workout, or log habit meditation."
            return msg, msg
        today_s = self._today().isoformat()
        lines, done_today, pending = [], 0, []
        for name, days in sorted(data.items()):
            streak = self._streak(days, self._today())
            done = today_s in days
            done_today += int(done)
            if not done:
                pending.append(name)
            mark = "[done]" if done else "[    ]"
            lines.append(f"{mark} {name} — {streak} day streak ({len(days)} total)")
        shown = f"Habits ({done_today}/{len(data)} done today):\n" + "\n".join(lines)
        spoken = f"You've done {done_today} of {len(data)} habits today."
        if pending:
            spoken += " Still left today: " + ", ".join(pending[:3]) + "."
        return shown, spoken

    def undone_today(self) -> list[str]:
        data = self._load()
        today_s = self._today().isoformat()
        return [name for name, days in sorted(data.items()) if today_s not in days]


class ExpenseTracker:
    def __init__(self, path: Path, now: Callable[[], datetime] = datetime.now):
        self.path = Path(path)
        self._now = now

    def _load(self) -> list[dict]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, list) or not all(isinstance(row, dict) and
                    {"at", "amount", "item", "category"} <= row.keys() for row in data):
                raise ValueError("invalid expense ledger")
            return data
        except ValueError as exc:
            keep_damaged(self.path)
            raise ValueError("The expense ledger is damaged; no expenses were changed.") from exc

    def _save(self, items: list[dict]) -> None:
        write_text_atomic(self.path, json.dumps(items, indent=2))

    def export_excel(self) -> Path:
        from openpyxl import Workbook
        rows = self._load()
        target = self.path.with_name("NEO Expenses (generated).xlsx")
        target.parent.mkdir(parents=True, exist_ok=True)
        book = Workbook()
        sheet = book.active
        sheet.title = "Expenses"
        sheet.append(["When", "Amount", "Item", "Category"])
        for n, row in enumerate(rows, 2):
            sheet.append([row["at"], row["amount"], row["item"], row["category"]])
            for col in (1, 3, 4):
                sheet.cell(n, col).data_type = "s"
            sheet.cell(n, 2).number_format = "#,##0.00"
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for col, width in zip("ABCD", (20, 14, 42, 18)):
            sheet.column_dimensions[col].width = width
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as handle:
            tmp = Path(handle.name)
        try:
            book.save(tmp)
            tmp.replace(target)
        finally:
            book.close()
            tmp.unlink(missing_ok=True)
        return target

    def add(self, amount: float, item: str, category: str = "") -> tuple[str, str]:
        val = round(float(amount), 2)
        if not math.isfinite(val) or val <= 0:
            return "The amount must be greater than zero.", "The amount must be greater than zero."
        label = re.sub(r"\s+", " ", str(item or "expense")).strip(" .")[:80]
        cat = (category or categorise_expense(label)).lower()
        items = self._load()
        items.append({"at": self._now().strftime("%Y-%m-%d %H:%M"), "amount": val, "item": label, "category": cat})
        self._save(items)
        amt = f"{val:g}"
        msg = f"Logged {amt} for {label} ({cat})."
        try:
            target = self.export_excel()
        except (OSError, ImportError, ValueError) as exc:
            note = " Ledger saved; Excel not refreshed. Do not log it again. Close the workbook and say 'export expenses to Excel'."
            return msg + note + f" ({exc})", msg + note
        return msg + f"\nExcel: {target}", msg

    def summary(self, period: str = "week") -> tuple[str, str]:
        items = self._load()
        if not items:
            msg = "No expenses logged yet. Say: I spent 450 on lunch."
            return msg, msg
        now = self._now()
        p = (period or "week").lower()
        if p == "today":
            cutoff = now.strftime("%Y-%m-%d")
            title = "today"
        elif p == "month":
            cutoff = (now - timedelta(days=30)).strftime("%Y-%m-%d")
            title = "in the last 30 days"
        else:
            cutoff = (now - timedelta(days=7)).strftime("%Y-%m-%d")
            title = "in the last 7 days"
        picked = [x for x in items if str(x.get("at", ""))[:10] >= cutoff]
        if not picked:
            msg = f"No expenses logged {title}."
            return msg, msg
        total = round(sum(float(x.get("amount", 0)) for x in picked), 2)
        by_cat: Counter = Counter()
        for x in picked:
            by_cat[x.get("category", "other")] += float(x.get("amount", 0))
        lines = [f"Spending {title}: {total:g} across {len(picked)} item{'s' if len(picked) != 1 else ''}."]
        for cat, amt in by_cat.most_common(6):
            lines.append(f"- {cat}: {round(amt, 2):g}")
        top_cat, top_amt = by_cat.most_common(1)[0]
        spoken = f"You spent {total:g} {title} across {len(picked)} items. Most of it went to {top_cat} at {round(top_amt, 2):g}."
        return "\n".join(lines), spoken


def build_day_plan(todos, habits: HabitTracker | None, notes_file: Path | None, now: datetime) -> tuple[str, str]:
    """Turn open tasks, overdue items, and undone habits into a clear, time-blocked plan for the rest of today."""
    open_tasks = list(todos.open()) if todos is not None else []
    overdue_ids = {t.id for t in (todos.overdue() if todos is not None else [])}
    overdue = [t for t in open_tasks if t.id in overdue_ids]
    due_today = [t for t in open_tasks if t.id not in overdue_ids and t.due and t.due[:10] == now.strftime("%Y-%m-%d")]
    later = [t for t in open_tasks if t not in overdue and t not in due_today]
    undone_habits = habits.undone_today() if habits is not None else []

    ordered = ([(t.title, "overdue") for t in overdue]
               + [(t.title, "due today") for t in due_today]
               + [(t.title, "open task") for t in later[:3]]
               + [(f"Habit: {h}", "daily habit") for h in undone_habits[:2]])

    if not ordered:
        msg = "Your task list and habits are clear for today. Pick one deep-focus goal and say: start a 25 minute focus session."
        return msg, msg

    slot = now.replace(minute=(now.minute // 15 + 1) * 15 % 60, second=0, microsecond=0)
    if now.minute >= 45:
        slot += timedelta(hours=1)
    lines = [f"Plan for the rest of {now.strftime('%A, %d %B')}:"]
    for idx, (title, tag) in enumerate(ordered[:6], 1):
        end = slot + timedelta(minutes=30)
        lines.append(f"{idx}. {slot.strftime('%H:%M')}–{end.strftime('%H:%M')}  {title}  ({tag})")
        slot = end + timedelta(minutes=10)

    first_title, first_tag = ordered[0]
    spoken = (f"I've put together a {min(len(ordered), 6)}-block plan on your screen. "
              f"Start with {first_title}, which is {first_tag}. "
              + (f"After that, {ordered[1][0]}." if len(ordered) > 1 else ""))
    return "\n".join(lines), spoken


def top_priority(todos, habits: HabitTracker | None, now: datetime) -> tuple[str, str]:
    open_tasks = list(todos.open()) if todos is not None else []
    overdue = list(todos.overdue()) if todos is not None else []
    if overdue:
        t = overdue[0]
        msg = f"Your top priority is '{t.title}' — it's overdue. Say: start a 25 minute focus session, to knock it out."
        return msg, msg
    due_today = [t for t in open_tasks if t.due and t.due[:10] == now.strftime("%Y-%m-%d")]
    if due_today:
        t = due_today[0]
        msg = f"Your top priority is '{t.title}', which is due today."
        return msg, msg
    if open_tasks:
        t = open_tasks[0]
        msg = f"Nothing is overdue. Next up on your list: '{t.title}'."
        return msg, msg
    undone = habits.undone_today() if habits is not None else []
    if undone:
        msg = f"No open tasks. You still have your daily habit '{undone[0]}' left for today."
        return msg, msg
    msg = "You have no overdue or open tasks right now. You're all caught up!"
    return msg, msg


def person_dossier(name: str, facts, todos, notes_file: Path | None, apps) -> tuple[str, str]:
    """Everything NEO knows locally about a person across facts, tasks, notes, and applications."""
    who = re.sub(r"\s+", " ", str(name)).strip(" ?.")
    if not who:
        return "Who do you want me to look up?", "Who do you want me to look up?"
    low = who.lower()
    sections = []
    if facts is not None:
        hits = [getattr(f, "text", str(f)) for f in facts.search(who, limit=6, touch=False)]
        if hits:
            sections.append("Memory:\n" + "\n".join(f"- {h}" for h in hits))
    if todos is not None:
        thits = [t.title + (f" (due {t.due[:10]})" if t.due else "") for t in todos.open() if low in t.title.lower()]
        if thits:
            sections.append("Open tasks:\n" + "\n".join(f"- {h}" for h in thits))
    if notes_file is not None and notes_file.exists():
        nhits = [line.split(" | ", 1)[-1] for line in notes_file.read_text(encoding="utf-8").splitlines() if low in line.lower()]
        if nhits:
            sections.append("Notes:\n" + "\n".join(f"- {h}" for h in nhits[-5:]))
    if apps is not None:
        items = list(getattr(apps, "applications", None) or (apps.list() if hasattr(apps, "list") else []))
        ahits = [f"{a.company} ({a.role}, {a.status})" for a in items if low in (a.company + " " + a.role + " " + getattr(a, "notes", "")).lower()]
        if ahits:
            sections.append("Applications:\n" + "\n".join(f"- {h}" for h in ahits[:5]))
    if not sections:
        msg = f"I don't have anything saved about {who} yet. Say: remember that {who} is..."
        return msg, msg
    shown = f"What I know about {who}:\n" + "\n\n".join(sections)
    first_line = sections[0].splitlines()[1].lstrip("- ") if len(sections[0].splitlines()) > 1 else ""
    spoken = f"I found {len(sections)} place{'s' if len(sections) != 1 else ''} mentioning {who}. {first_line}"
    return shown, spoken


def _wiki_fetch(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "NEO-local-assistant/1.3"})
    with urllib.request.urlopen(req, timeout=8) as resp:
        return json.loads(resp.read().decode("utf-8"))


def research_topic(topic: str, drafts_folder: Path | None = None, fetch: Callable[[str], dict] | None = None,
                   rss_fetch: Callable[[str], str] | None = None,
                   now: Callable[[], datetime] = datetime.now) -> tuple[str, str]:
    """Multi-source research brief: Wikipedia REST summary + DuckDuckGo Instant Answer + Google News RSS fallback.
    All requests are logged in the Privacy Ledger; saves a clean cited brief to Documents/NEO Drafts."""
    clean = re.sub(r"\s+", " ", str(topic)).strip(" ?.!")[:120]
    if not clean:
        return "What topic should I research?", "What topic should I research?"
    slug = urllib.parse.quote(clean.replace(" ", "_"))
    getter = fetch or _wiki_fetch
    title, extract, sources = clean, "", []
    try:
        data = getter(f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}")
        title = str(data.get("title") or clean)
        extract = str(data.get("extract") or "").strip()
        if extract:
            sources.append("Wikipedia")
    except Exception:
        pass
    if not extract:
        try:
            ddg = getter("https://api.duckduckgo.com/?format=json&no_html=1&skip_disambig=1&q=" + urllib.parse.quote(clean))
            extract = str(ddg.get("AbstractText") or "").strip()
            if extract:
                sources.append(str(ddg.get("AbstractSource") or "DuckDuckGo"))
        except Exception:
            pass
    news_lines = []
    if rss_fetch is not None or not extract:
        shown_n, _ = latest_news(clean, limit=3, fetch=rss_fetch)
        if shown_n.startswith("Top "):
            news_lines = shown_n.splitlines()[1:]
            sources.append("Google News")
    if not extract and not news_lines:
        return (f"I couldn't reach Wikipedia or news sources to research '{clean}'. Check your internet connection or computer clock.",
                f"I couldn't reach online sources to research {clean}. Check your internet connection.")
    body_parts = ([extract] if extract else []) + (["Recent headlines:\n" + "\n".join(news_lines)] if news_lines else [])
    body = "\n\n".join(body_parts)
    src_str = " + ".join(sources)
    saved_note = ""
    if drafts_folder is not None:
        drafts_folder.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^\w\- ]", "", title)[:40].strip() or "topic"
        out = drafts_folder / f"{now():%Y-%m-%d} research - {safe}.txt"
        write_text_atomic(out, f"{title}\n{'=' * len(title)}\n\n{body}\n\nSources: {src_str}\n")
        saved_note = f"\n\n(Saved brief to {out})"
    sentences = re.split(r"(?<=[.!?])\s+", extract) if extract else [n.split(". ", 1)[-1].rsplit(" - ", 1)[0] for n in news_lines[:2]]
    spoken = " ".join(sentences[:2])
    return f"{title} ({src_str}):\n{body}{saved_note}", spoken


def mail_digest(mailbox, limit: int = 10) -> tuple[str, str]:
    """Triage unread emails into Security/Alerts, People/Action, and Updates (strictly read-only)."""
    if mailbox is None:
        msg = "Email is not connected yet. Run: python -m neo.setup_accounts"
        return msg, msg
    messages = mailbox.unread(limit=limit)
    if not messages:
        return "Your inbox has no unread emails right now.", "Your inbox has no unread emails right now."
    alerts, updates, people = [], [], []
    alert_re = re.compile(r"\b(?:security|alert|verify|verification|password|login|sign-?in|2-?step|otp|suspicious)\b", re.I)
    update_re = re.compile(r"\b(?:noreply|no-reply|newsletter|digest|notification|receipt|invoice|welcome|finish setting up)\b", re.I)
    for m in messages:
        line = m.line()
        if alert_re.search(m.subject):
            alerts.append(line)
        elif update_re.search(m.sender + " " + m.subject):
            updates.append(line)
        else:
            people.append(line)
    parts = [f"Inbox digest ({len(messages)} unread):"]
    if people:
        parts.append("People / Action:\n" + "\n".join(f"- {x}" for x in people))
    if alerts:
        parts.append("Security & Alerts:\n" + "\n".join(f"- {x}" for x in alerts))
    if updates:
        parts.append("Updates & Automated:\n" + "\n".join(f"- {x}" for x in updates))
    spoken = f"You have {len(messages)} unread email{'s' if len(messages) != 1 else ''}: "
    counts = []
    if people:
        counts.append(f"{len(people)} from people")
    if alerts:
        counts.append(f"{len(alerts)} security alert{'s' if len(alerts) != 1 else ''}")
    if updates:
        counts.append(f"{len(updates)} automated update{'s' if len(updates) != 1 else ''}")
    spoken += ", ".join(counts) + ". Say 'read the first email' to hear one."
    return "\n\n".join(parts), spoken


def upcoming_meeting_alert(calendar, now: datetime, within_minutes: int = 15, announced: set[str] | None = None) -> str | None:
    """Return a proactive alert string if a calendar event starts within `within_minutes` and hasn't been announced yet."""
    if calendar is None:
        return None
    announced = announced if announced is not None else set()
    try:
        events = calendar.between(now, now + timedelta(minutes=within_minutes))
    except Exception:
        return None
    for ev in events:
        key = f"{ev.title}|{ev.start.isoformat()}"
        if key in announced:
            continue
        mins = max(1, int((ev.start.replace(tzinfo=None) - now.replace(tzinfo=None)).total_seconds() // 60))
        announced.add(key)
        return f"Heads up: '{ev.title}' starts in {mins} minute{'s' if mins != 1 else ''}."
    return None


def _rss_fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "NEO-local-assistant/1.3"})
    with urllib.request.urlopen(req, timeout=8) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def latest_news(topic: str = "", limit: int = 5, fetch: Callable[[str], str] | None = None) -> tuple[str, str]:
    """Fetch top news headlines via Google News RSS (text-only, logged in Privacy Ledger)."""
    import xml.etree.ElementTree as ET
    clean = re.sub(r"\s+", " ", str(topic or "")).strip(" ?.!")[:80]
    url = ("https://news.google.com/rss/search?hl=en-IN&gl=IN&ceid=IN:en&q=" + urllib.parse.quote(clean)
           if clean else "https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en")
    getter = fetch or _rss_fetch
    try:
        xml_text = getter(url)
        root = ET.fromstring(xml_text)
    except Exception:
        return ("I couldn't reach the news feed right now. Check your internet connection or computer clock.",
                "I couldn't reach the news feed right now. Check your internet connection.")
    titles = []
    for item in root.findall(".//item")[:limit]:
        t = (item.findtext("title") or "").strip()
        if t:
            titles.append(t)
    if not titles:
        msg = f"I didn't find any recent headlines{(' for ' + clean) if clean else ''}."
        return msg, msg
    header = f"Top {len(titles)} headlines{(' on ' + clean) if clean else ''} (Google News):"
    shown = header + "\n" + "\n".join(f"{i}. {t}" for i, t in enumerate(titles, 1))
    spoken = f"Here are the top headlines{(' on ' + clean) if clean else ''}. " + ". ".join(t.rsplit(" - ", 1)[0] for t in titles[:3]) + "."
    return shown, spoken
