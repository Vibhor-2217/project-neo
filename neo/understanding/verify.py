"""Checking an answer against the goal before it is shown, and learning from how things turn out.

`Verifier.check` asks: did NEO do what the sentence was for? If not, or if it is not sure, the answer says so
instead of presenting a guess as fact. `Outcomes` keeps a record of what worked, so the router can prefer approaches
that have been succeeding (and stop using one that keeps failing).
"""

from dataclasses import dataclass

from neo.core.tasks import DONE, FAILED, TaskStore
from neo.response import Response
from neo.understanding.intent import COMMAND, Intent

LOW_CONFIDENCE = 0.6
MIN_ATTEMPTS = 5            # how many tries before a failure rate is believed
GIVE_UP_BELOW = 0.35        # an approach that succeeds less often than this stops being used
RECENT_DAYS = 7             # older outcomes no longer decide anything


@dataclass
class Verdict:
    ok: bool
    note: str = ""


class Verifier:
    def check(self, intent: Intent, response: Response, acted: bool, ok: bool, previous: Response | None) -> Verdict:
        """`acted`: a tool ran. `ok`: it ran without error."""
        if response.silent:
            return Verdict(intent.kind in ("ack",), "empty answer")
        if intent.kind == COMMAND and acted and not ok:
            return Verdict(False, "the action failed")
        if previous is not None and previous.display == response.display and intent.kind != "ack" and len(response.display) > 25 \
                and intent.obj and previous.display != "":
            return Verdict(False, "repeated the last answer")
        return Verdict(True)

    def hedge(self, intent: Intent, response: Response, acted: bool, ok: bool) -> Response:
        """Say out loud that NEO is not certain, when it acted on a low-confidence reading."""
        if acted and ok and intent.kind == COMMAND and intent.confidence < LOW_CONFIDENCE and not response.silent:
            return Response(response.display + "\n(If that's not what you meant, say no and tell me again.)",
                            response.speech + " If that's not what you meant, say no.", response.title, response.more, response.mood)
        return response


class Latency:
    """How long each kind of route takes (instant rule, chat model, tool...), so the cheapest adequate one is chosen
    and slow ones show up. Kept in memory, with the last 200 timings per route."""

    def __init__(self):
        self._seconds: dict[str, list[float]] = {}

    def record(self, route: str, seconds: float) -> None:
        bucket = self._seconds.setdefault(route, [])
        bucket.append(seconds)
        del bucket[:-200]

    def stats(self, route: str) -> dict | None:
        values = sorted(self._seconds.get(route, []))
        if not values:
            return None
        return {"count": len(values), "mean": sum(values) / len(values), "p95": values[min(len(values) - 1, int(len(values) * 0.95))],
                "max": values[-1]}


class Outcomes:
    """Success and failure per kind of work, kept in the task store.

    Only the kind of work, its route and whether it worked are kept: never the sentence that asked for it. Old results stop
    counting after RECENT_DAYS, so an approach that was switched off for failing is tried again once the evidence is stale
    (after a fix or a model change) instead of staying off forever.
    """

    def __init__(self, store: TaskStore):
        self.store = store
        store.rewrite(lambda t: setattr(t, "goal", t.kind) if t.goal != t.kind else None)   # older records kept the sentence

    def record(self, kind: str, ok: bool, goal: str = "", route: str = "") -> None:
        self.store.create(kind, kind=kind, agent=route, status=DONE if ok else FAILED)

    def _recent(self, kind: str) -> list:
        since = self.store.clock() - RECENT_DAYS * 86400
        return [t for t in self.store.all() if t.kind == kind and t.finished and t.updated >= since][-20:]

    def rate(self, kind: str) -> float | None:
        recent = self._recent(kind)
        return sum(t.status == DONE for t in recent) / len(recent) if recent else None

    def trusted(self, kind: str) -> bool:
        """False once an approach has had enough recent tries and keeps failing."""
        recent = self._recent(kind)
        if len(recent) < MIN_ATTEMPTS:
            return True
        return sum(t.status == DONE for t in recent) / len(recent) >= GIVE_UP_BELOW

    def report(self, latency: "Latency | None" = None, top: int = 6) -> tuple[str, str]:
        """(screen, speech): how often each kind of work succeeded recently, and how long each route takes this session."""
        since = self.store.clock() - RECENT_DAYS * 86400
        counts: dict[str, list[int]] = {}
        for task in self.store.all():
            if task.finished and task.updated >= since and task.kind and task.kind != "clarify":
                counts.setdefault(task.kind, [0, 0])[task.status == DONE] += 1
        lines = [f"Last {RECENT_DAYS} days:"]
        ranked = sorted(counts.items(), key=lambda item: -sum(item[1]))
        for kind, (failed, done) in ranked[:top]:
            lines.append(f"  {kind}: {done} of {done + failed} worked")
        if not ranked:
            lines.append("  nothing recorded yet")
        if not self.trusted("llm_tools"):
            lines.append("  model-chosen actions are paused: they kept failing. I'll try them again when that record is older.")
        timings = [(route, latency.stats(route)) for route in ("instant", "semantic", "follow_up", "everyday", "tools", "chat", "clarify")
                   ] if latency is not None else []
        timings = [(route, s) for route, s in timings if s]
        if timings:
            lines.append("This session (typical / slowest 5%):")
            lines += [f"  {route}: {s['mean']:.2f}s / {s['p95']:.2f}s over {s['count']}" for route, s in timings]
        total = sum(sum(c) for c in counts.values())
        worked = sum(c[1] for c in counts.values())
        spoken = (f"In the last {RECENT_DAYS} days, {worked} of {total} actions worked. The details are on your screen."
                  if total else "I haven't recorded any actions yet.")
        return "\n".join(lines), spoken
