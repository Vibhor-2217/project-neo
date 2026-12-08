"""Approvals with buttons. When the dashboard is open, a question that would be asked by voice ("Close Chrome? yes or no") appears there
instead, with Approve and Deny buttons. The strictest tier cannot be clicked through: for an "I confirm" action the page asks you to
type the exact words. A question nobody answers is denied after a while, and "stand down" denies everything waiting.
"""

import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from neo.voice.wake import parse_strict_confirmation

TIMEOUT_S = 120.0
HISTORY = 40


@dataclass
class Approval:
    id: int
    question: str
    strict: bool
    created: float
    status: str = "pending"                      # pending | approved | denied | timeout | cancelled
    answered: float = 0.0
    event: threading.Event = field(default_factory=threading.Event, repr=False)

    def public(self) -> dict:
        return {"id": self.id, "question": self.question, "strict": self.strict, "created": self.created, "status": self.status, "answered": self.answered}


class ApprovalBroker:
    def __init__(self, present: Callable[[], bool] = lambda: False, timeout: float = TIMEOUT_S, clock: Callable[[], float] = time.time,
                 audit=None, notify: Callable[[str, str, str], None] | None = None):
        """`present()` says whether a dashboard is open to answer; if not, questions go to the usual voice or keyboard prompt."""
        self.present, self.timeout, self.clock, self.audit, self.notify = present, timeout, clock, audit, notify
        self._items: list[Approval] = []
        self._next = 1
        self._lock = threading.Lock()

    # ---- asking ---------------------------------------------------------------------------------------------------------------------
    def wrap(self, original: Callable[[str], bool], strict: bool = False) -> Callable[[str], bool]:
        def ask(question: str) -> bool:
            if not self.present():
                return original(question)
            return self.ask(question.replace("[y/N]", "").strip(), strict)
        return ask

    def ask(self, question: str, strict: bool = False) -> bool:
        with self._lock:
            item = Approval(self._next, question, strict, self.clock())
            self._next += 1
            self._items.append(item)
        if self.audit:
            self.audit.record("approval_asked", id=item.id, strict=strict, question=question[:160])
        if item.event.wait(self.timeout):
            return item.status == "approved"
        self._finish(item, "timeout")
        if self.notify:
            self.notify(f"No answer to: {question[:120]} (denied)", "warning", "approvals")
        return False

    # ---- answering ------------------------------------------------------------------------------------------------------------------
    def resolve(self, approval_id: int, decision: str, phrase: str = "") -> tuple[bool, str]:
        """(ok, message). For a strict approval, "approve" only works with the exact phrase typed by the person."""
        with self._lock:
            item = next((i for i in self._items if i.id == approval_id), None)
        if item is None:
            return False, "that question is not there any more"
        if item.status != "pending":
            return False, f"it was already {item.status}"
        if decision == "approve":
            if item.strict and parse_strict_confirmation(phrase) is not True:
                return False, "this one needs you to type exactly: I confirm"
            self._finish(item, "approved")
            return True, "approved"
        if decision == "deny":
            self._finish(item, "denied")
            return True, "denied"
        return False, "answer approve or deny"

    def cancel_all(self, reason: str = "cancelled") -> int:
        pending = self.pending()
        for item in pending:
            self._finish(item, "cancelled")
        return len(pending)

    def _finish(self, item: Approval, status: str) -> None:
        with self._lock:
            if item.status != "pending":
                return
            item.status, item.answered = status, self.clock()
        if self.audit:
            self.audit.record("approval_answered", id=item.id, status=status, via="dashboard")
        item.event.set()

    # ---- looking --------------------------------------------------------------------------------------------------------------------
    def pending(self) -> list[Approval]:
        with self._lock:
            return [i for i in self._items if i.status == "pending"]

    def view(self) -> dict:
        with self._lock:
            del self._items[:-HISTORY]
            items = list(self._items)
        return {"pending": [i.public() for i in items if i.status == "pending"], "recent": [i.public() for i in reversed(items) if i.status != "pending"][:10]}
