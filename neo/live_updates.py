"""Real-time updates while NEO runs: new email and meetings about to start are announced as they happen.

A background thread looks at the inbox every 3 minutes (read-only, one IMAP connection; the first look only notes what is
already there, so old mail is never announced) and at the calendar every minute (a meeting starting within 10 minutes is
announced once). Findings wait in a queue; the assistant's alert loop says them when NEO is not busy, speaking or in standby.

Reads: unread mail headers (sender and subject), calendar events. Writes: nothing. Network: the mail server, as for "check my email".
"""

from __future__ import annotations

import queue
import re
import threading
import time
from datetime import datetime, timedelta
from typing import Callable


class LiveUpdates:
    def __init__(self, mailbox: Callable[[], object] | None, calendar=None, now: Callable[[], datetime] = datetime.now,
                 audit=None, mail_every_s: float = 180.0, calendar_every_s: float = 60.0, soon_minutes: int = 10):
        self.mailbox = mailbox                # () -> mailbox or None (mail not set up)
        self.calendar = calendar              # CalendarHub: events_between(start, end)
        self.now = now
        self.audit = audit
        self.mail_every_s, self.calendar_every_s, self.soon_minutes = mail_every_s, calendar_every_s, soon_minutes
        self.updates: queue.Queue[str] = queue.Queue()
        self.enabled = True
        self._seen_mail: set[str] | None = None        # None until the first look
        self._announced_events: set[str] = set()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- one look at each source (also called directly by tests) --------------------------------------------------------------
    def check_mail(self) -> list[str]:
        box = self.mailbox() if self.mailbox is not None else None
        if box is None:
            return []
        messages = box.unread(limit=15)
        uids = {m.uid for m in messages}
        if self._seen_mail is None:                    # the first look: what is already there is not news
            self._seen_mail = uids
            return []
        new = [m for m in messages if m.uid not in self._seen_mail]
        self._seen_mail |= uids
        if not new:
            return []
        senders = []
        for message in new:
            who = re.sub(r"<.*?>", "", message.sender).strip().strip('"') or message.sender
            if who not in senders:
                senders.append(who)
        if len(new) == 1:
            subject = new[0].subject.strip() or "no subject"
            said = f"New email from {senders[0]}: {subject}" + ("" if subject[-1] in ".?!" else ".")
        else:
            said = f"{len(new)} new emails, from {', '.join(senders[:3])}" + (" and others" if len(senders) > 3 else "") + "."
        return [said + " Say: check my email, to go through them."]

    def check_calendar(self) -> list[str]:
        if self.calendar is None:
            return []
        now = self.now()
        said = []
        for event in self.calendar.events_between(now, now + timedelta(minutes=self.soon_minutes)):
            start = event.start.replace(tzinfo=None) if getattr(event.start, "tzinfo", None) else event.start
            if start < now:
                continue
            key = f"{event.title}|{start.isoformat()}"
            if key in self._announced_events:
                continue
            self._announced_events.add(key)
            minutes = max(1, round((start - now).total_seconds() / 60))
            said.append(f"Heads up: {event.title} starts in {minutes} minute{'s' if minutes != 1 else ''}.")
        return said

    # ---- the background thread ---------------------------------------------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None:
            return

        def loop():
            next_mail = next_calendar = 0.0
            while not self._stop.wait(5.0):
                if not self.enabled:
                    continue
                clock = time.monotonic()
                for due, every, check, name in ((next_calendar, self.calendar_every_s, self.check_calendar, "calendar"),
                                                (next_mail, self.mail_every_s, self.check_mail, "mail")):
                    if clock < due:
                        continue
                    try:
                        for line in check():
                            self.updates.put(line)
                            if self.audit is not None:
                                self.audit.record("live_update", source=name, text=line[:160])
                    except Exception as exc:          # offline, or the server refused: try again next round
                        if self.audit is not None:
                            self.audit.record("live_update_error", source=name, error=str(exc)[:120])
                    if name == "calendar":
                        next_calendar = clock + every
                    else:
                        next_mail = clock + every

        self._thread = threading.Thread(target=loop, name="live-updates", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def pending(self) -> list[str]:
        out = []
        while True:
            try:
                out.append(self.updates.get_nowait())
            except queue.Empty:
                return out
