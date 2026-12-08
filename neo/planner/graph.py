"""A goal broken into steps: a task graph with dependencies, priorities and deadlines."""

import time
from dataclasses import dataclass, field
from typing import Callable

PENDING, RUNNING, DONE, FAILED, SKIPPED, CANCELLED = "pending", "running", "done", "failed", "skipped", "cancelled"
FINISHED = {DONE, FAILED, SKIPPED, CANCELLED}


class PlanError(ValueError):
    """The plan is not usable (a cycle, a missing step, too many steps)."""


MAX_STEPS = 12


@dataclass
class Step:
    id: str
    command: str                                   # a sentence NEO understands: it runs through the normal safety layer
    depends_on: list[str] = field(default_factory=list)
    priority: int = 5                              # 1 urgent .. 9 whenever
    deadline: float | None = None                  # epoch seconds
    parallel_safe: bool = False                    # read-only, so it may run beside other steps
    optional: bool = False                         # a failure does not stop the plan
    expect: str = ""                               # text the result must contain, to count as done (self-verification)
    retries: int = 1
    status: str = PENDING
    result: str = ""
    error: str = ""
    started: float = 0.0
    finished: float = 0.0
    verify: Callable[[str], bool] | None = field(default=None, repr=False)

    @property
    def seconds(self) -> float:
        return max(0.0, self.finished - self.started) if self.finished else 0.0


class TaskGraph:
    def __init__(self, goal: str):
        self.goal = goal
        self.steps: dict[str, Step] = {}

    def add(self, command: str, *, id: str | None = None, after: list[str] | None = None, **fields) -> Step:
        if len(self.steps) >= MAX_STEPS:
            raise PlanError(f"a plan can have at most {MAX_STEPS} steps")
        step = Step(id or f"s{len(self.steps) + 1}", command, list(after or []), **fields)
        if step.id in self.steps:
            raise PlanError(f"duplicate step id {step.id}")
        self.steps[step.id] = step
        return step

    # ------------------------------------------------------------------ checking and ordering
    def validate(self) -> None:
        for step in self.steps.values():
            for dep in step.depends_on:
                if dep not in self.steps:
                    raise PlanError(f"step {step.id} waits for {dep}, which does not exist")
        self.order()                                # raises on a cycle

    def order(self) -> list[Step]:
        """A valid running order: dependencies first, then by priority, deadline and position."""
        remaining = dict(self.steps)
        done: set[str] = set()
        ordered: list[Step] = []
        position = {sid: i for i, sid in enumerate(self.steps)}
        while remaining:
            ready = [s for s in remaining.values() if all(d in done for d in s.depends_on)]
            if not ready:
                raise PlanError("the steps depend on each other in a circle")
            ready.sort(key=lambda s: (s.priority, s.deadline if s.deadline is not None else float("inf"), position[s.id]))
            chosen = ready[0]
            ordered.append(chosen)
            done.add(chosen.id)
            del remaining[chosen.id]
        return ordered

    def ready(self) -> list[Step]:
        """Steps that can start now: pending, with every dependency done. Best priority first."""
        found = [s for s in self.steps.values() if s.status == PENDING
                 and all(self.steps[d].status == DONE for d in s.depends_on)]
        found.sort(key=lambda s: (s.priority, s.deadline if s.deadline is not None else float("inf")))
        return found

    def blocked(self) -> list[Step]:
        """Pending steps that can never run because something they need failed or was skipped."""
        bad = {sid for sid, s in self.steps.items() if s.status in (FAILED, SKIPPED, CANCELLED)}
        return [s for s in self.steps.values() if s.status == PENDING and any(d in bad for d in s.depends_on)]

    # ------------------------------------------------------------------ progress
    @property
    def finished(self) -> bool:
        return all(s.status in FINISHED for s in self.steps.values())

    def progress(self) -> tuple[int, int]:
        return sum(s.status == DONE for s in self.steps.values()), len(self.steps)

    def overdue(self, now: float | None = None) -> list[Step]:
        now = time.time() if now is None else now
        return [s for s in self.steps.values() if s.deadline is not None and s.deadline < now and s.status not in (DONE, SKIPPED)]

    def summary(self) -> str:
        done, total = self.progress()
        lines = [f"Plan: {self.goal} ({done} of {total} done)"]
        for step in self.order() if not self._cyclic() else self.steps.values():
            mark = {"done": "[x]", "failed": "[!]", "skipped": "[-]", "cancelled": "[-]", "running": "[>]"}.get(step.status, "[ ]")
            lines.append(f"{mark} {step.id}: {step.command}" + (f"  (after {', '.join(step.depends_on)})" if step.depends_on else ""))
        return "\n".join(lines)

    def _cyclic(self) -> bool:
        try:
            self.order()
            return False
        except PlanError:
            return True
