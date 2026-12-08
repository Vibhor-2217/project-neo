"""Reading the audit log to see where NEO fell short: tools that fail, questions you keep refusing, sentences it did not understand, slow actions."""

import json
import re
import statistics
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path


@dataclass
class ToolStats:
    ok: int = 0
    failed: int = 0
    cancelled: int = 0
    seconds: list[float] = field(default_factory=list)
    errors: Counter = field(default_factory=Counter)

    @property
    def calls(self) -> int:
        return self.ok + self.failed

    @property
    def failure_rate(self) -> float:
        return self.failed / self.calls if self.calls else 0.0

    @property
    def decline_rate(self) -> float:
        asked = self.cancelled + self.ok
        return self.cancelled / asked if asked else 0.0

    def p90(self) -> float:
        return statistics.quantiles(self.seconds, n=10)[-1] if len(self.seconds) >= 5 else (max(self.seconds) if self.seconds else 0.0)


@dataclass
class Analysis:
    days: int = 0
    requests: int = 0
    tools: dict[str, ToolStats] = field(default_factory=lambda: defaultdict(ToolStats))
    not_understood: Counter = field(default_factory=Counter)        # sentences that went to a clarifying question
    misheard: Counter = field(default_factory=Counter)              # sentences speech recognition was unsure of
    repeated_answers: int = 0
    chat_failures: int = 0
    blocked_claims: int = 0
    ungrounded: int = 0

    def summary_lines(self) -> list[str]:
        lines = [f"Last {self.days} days: {self.requests} requests."]
        for name, s in sorted(self.tools.items(), key=lambda kv: -kv[1].calls)[:8]:
            lines.append(f"  {name}: {s.ok} worked, {s.failed} failed" + (f", {s.cancelled} declined" if s.cancelled else "") + (f", slowest 10% over {s.p90():.1f}s" if s.p90() > 3 else ""))
        if self.not_understood:
            lines.append(f"  Did not understand {sum(self.not_understood.values())} sentences ({len(self.not_understood)} different).")
        if self.misheard:
            lines.append(f"  Unsure what you said {sum(self.misheard.values())} times.")
        for label, n in (("repeated an answer", self.repeated_answers), ("the language model failed", self.chat_failures), ("blocked a false claim of action", self.blocked_claims),
                         ("an invented target was caught", self.ungrounded)):
            if n:
                lines.append(f"  {label}: {n}")
        return lines


def _normal(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]", "", text.lower())).strip()


def read_audit(path: Path, days: int = 14, now: datetime | None = None) -> list[dict]:
    """Audit lines from the last `days` days. A damaged line is skipped, never fatal."""
    now = now or datetime.now()
    cutoff = (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    out = []
    from neo.audit import read_lines
    for line in read_lines(Path(path), since=cutoff[:10]):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and str(entry.get("ts", "")) >= cutoff:
            out.append(entry)
    return out


def analyze(entries: list[dict], days: int = 14) -> Analysis:
    result = Analysis(days=days)
    last_request = ""
    for e in entries:
        event = e.get("event")
        if event == "request":
            result.requests += 1
            last_request = str(e.get("text", ""))
        elif event == "route" and e.get("route") == "clarify" and last_request:
            result.not_understood[_normal(last_request)] += 1
        elif event == "low_confidence":
            result.misheard[_normal(str(e.get("text", "")))] += 1
        elif event == "outcome":
            stats = result.tools[str(e.get("tool", "?"))]
            stats.ok += bool(e.get("ok"))
            stats.failed += not e.get("ok")
            try:
                stats.seconds.append(float(e.get("seconds", 0)))
            except (TypeError, ValueError):
                pass
        elif event == "tool_error":
            result.tools[str(e.get("tool", "?"))].errors[re.sub(r"\d+", "N", str(e.get("error", ""))[:80])] += 1
        elif event == "cancelled":
            result.tools[str(e.get("tool", "?"))].cancelled += 1
        elif event == "verify_failed":
            result.repeated_answers += 1
        elif event == "chat_fallback":
            result.chat_failures += 1
        elif event == "claim_blocked":
            result.blocked_claims += 1
        elif event == "ungrounded":
            result.ungrounded += 1
    result.not_understood.pop("", None)
    result.misheard.pop("", None)
    return result
