"""Tasks: every piece of work NEO does for a goal is a record with a status, retries and a history.

  * `TaskStore` keeps the records (in memory, saved to a JSON file) so "what are you working on?" has an answer.
  * `JobControl` is how a long job is paused, resumed and cancelled. A job checks it between steps.
  * `CancelRegistry` is the kill switch: "stand down" cancels every registered job, agent and browser session.
  * `run_task` runs a function as a task: stamps the audit log, retries on failure, honours pause and cancel.
"""

import json
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from neo.core import context

PENDING, RUNNING, PAUSED, DONE, FAILED, CANCELLED, BLOCKED = (
    "pending", "running", "paused", "done", "failed", "cancelled", "blocked")
FINISHED = {DONE, FAILED, CANCELLED}
MAX_HISTORY = 50
KEEP = 500                 # records kept in memory and on disk; the oldest finished ones go first


class Cancelled(Exception):
    """Raised inside a job when it was cancelled ("stand down")."""


@dataclass
class TaskRecord:
    id: str
    goal: str
    status: str = PENDING
    agent: str = ""
    kind: str = ""                         # what sort of task: "open", "research", "plan"... for learning from outcomes
    priority: int = 5                      # 1 (urgent) .. 9 (whenever)
    deadline: float | None = None          # epoch seconds
    depends_on: list[str] = field(default_factory=list)
    parent: str = ""
    attempts: int = 0
    max_retries: int = 2
    result: str = ""
    error: str = ""
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)
    history: list[dict] = field(default_factory=list)

    @property
    def finished(self) -> bool:
        return self.status in FINISHED


class TaskStore:
    def __init__(self, path: Path | None = None, clock: Callable[[], float] = time.time):
        self.path = Path(path) if path else None
        self.clock = clock
        self._tasks: dict[str, TaskRecord] = {}
        self._lock = threading.RLock()
        if self.path:
            self._load()

    # ------------------------------------------------------------------ creating and finding
    def create(self, goal: str, **fields) -> TaskRecord:
        with self._lock:
            task = TaskRecord(id=uuid.uuid4().hex[:10], goal=goal, created=self.clock(), updated=self.clock(), **fields)
            self._tasks[task.id] = task
            self._note(task, "created")
            self._prune()
            self._save()
            return task

    def _prune(self) -> None:
        """Keep memory bounded in a long session: drop the oldest finished records beyond KEEP (unfinished ones always stay)."""
        extra = len(self._tasks) - KEEP
        if extra <= 0:
            return
        for task in sorted((t for t in self._tasks.values() if t.finished), key=lambda t: t.created)[:extra]:
            del self._tasks[task.id]

    def rewrite(self, change: Callable[[TaskRecord], object]) -> None:
        """Apply `change` to every record and save once (used to remove fields older versions stored)."""
        with self._lock:
            before = json.dumps([asdict(t) for t in self._tasks.values()])
            for task in self._tasks.values():
                change(task)
            if json.dumps([asdict(t) for t in self._tasks.values()]) != before:
                self._save()

    def get(self, task_id: str) -> TaskRecord | None:
        return self._tasks.get(task_id)

    def all(self) -> list[TaskRecord]:
        with self._lock:
            return sorted(self._tasks.values(), key=lambda t: t.created)

    def active(self) -> list[TaskRecord]:
        return [t for t in self.all() if not t.finished]

    def children(self, parent_id: str) -> list[TaskRecord]:
        return [t for t in self.all() if t.parent == parent_id]

    # ------------------------------------------------------------------ changing
    def update(self, task_id: str, status: str | None = None, note: str = "", **fields) -> TaskRecord:
        with self._lock:
            task = self._tasks[task_id]
            if status is not None and status != task.status:
                task.status = status
            for name, value in fields.items():
                setattr(task, name, value)
            task.updated = self.clock()
            self._note(task, note or (status or "updated"))
            self._save()
            return task

    def _note(self, task: TaskRecord, what: str) -> None:
        task.history.append({"at": round(self.clock(), 2), "status": task.status, "note": what[:200]})
        del task.history[:-MAX_HISTORY]

    # ------------------------------------------------------------------ learning from outcomes
    def success_rate(self, kind: str, agent: str = "") -> float | None:
        """Fraction of finished tasks of this kind that succeeded, or None if there is no history."""
        done = [t for t in self.all() if t.kind == kind and t.finished and t.status != CANCELLED and (not agent or t.agent == agent)]
        return sum(t.status == DONE for t in done) / len(done) if done else None

    # ------------------------------------------------------------------ saving
    def _save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = [asdict(t) for t in self._tasks.values()][-KEEP:]
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
        tmp.replace(self.path)

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for item in data if isinstance(data, list) else []:
            try:
                task = TaskRecord(**item)
            except TypeError:
                continue
            if task.status in (RUNNING, PAUSED, PENDING):              # a job cannot survive a restart
                task.status, task.error = CANCELLED, "NEO was restarted"
            self._tasks[task.id] = task


class JobControl:
    """Pause, resume and cancel for one long job. The job calls `checkpoint()` between steps."""

    def __init__(self):
        self._run = threading.Event()
        self._run.set()
        self._cancel = threading.Event()

    @property
    def paused(self) -> bool:
        return not self._run.is_set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def pause(self) -> None:
        self._run.clear()

    def resume(self) -> None:
        self._run.set()

    def cancel(self) -> None:
        self._cancel.set()
        self._run.set()                    # wake a paused job so it can see it was cancelled

    def checkpoint(self, poll: float = 0.05) -> None:
        """Call between steps. Blocks while paused, raises Cancelled if cancelled."""
        while not self._run.wait(poll):
            if self._cancel.is_set():
                break
        if self._cancel.is_set():
            raise Cancelled()


class CancelRegistry:
    """Everything that is running registers here, so one "stand down" can stop all of it."""

    def __init__(self):
        self._jobs: dict[str, JobControl] = {}
        self._hooks: dict[str, Callable[[], None]] = {}        # things that are not jobs: a browser, a recording
        self._lock = threading.Lock()
        self.stood_down = False

    def register(self, name: str, control: JobControl) -> None:
        with self._lock:
            self._jobs[name] = control
            if self.stood_down:
                control.cancel()

    def unregister(self, name: str) -> None:
        with self._lock:
            self._jobs.pop(name, None)

    def add_hook(self, name: str, stop: Callable[[], None]) -> None:
        """Something that must be shut down on stand down (close the browser, stop the camera)."""
        with self._lock:
            self._hooks[name] = stop

    def remove_hook(self, name: str) -> None:
        with self._lock:
            self._hooks.pop(name, None)

    def stand_down(self) -> list[str]:
        """Cancel every job and run every hook. Returns the names that were stopped."""
        with self._lock:
            self.stood_down = True
            jobs, hooks = dict(self._jobs), dict(self._hooks)
        for control in jobs.values():
            control.cancel()
        stopped = list(jobs)
        for name, stop in hooks.items():
            try:
                stop()
            except Exception:                                   # one broken hook must not leave the others running
                pass
            stopped.append(name)
        return stopped

    def resume(self) -> None:
        with self._lock:
            self.stood_down = False

    def running(self) -> list[str]:
        with self._lock:
            return list(self._jobs) + list(self._hooks)


def run_task(store: TaskStore, goal: str, work: Callable[[JobControl], str], *, agent: str = "", kind: str = "",
             retries: int = 2, registry: CancelRegistry | None = None, control: JobControl | None = None,
             audit=None, retry_delay: float = 0.0, **fields) -> TaskRecord:
    """Run `work(control)` as a task. It is retried on failure, and every audit line inside is stamped with the task.

    `work` returns the result text. It should call `control.checkpoint()` between steps so it can be paused or cancelled.
    """
    task = store.create(goal, agent=agent, kind=kind, max_retries=retries, **fields)
    control = control or JobControl()
    if registry is not None:
        registry.register(task.id, control)
    try:
        with context.acting(task_id=task.id, agent=agent or None):
            for attempt in range(1, retries + 2):
                store.update(task.id, RUNNING, attempts=attempt, note=f"attempt {attempt}")
                try:
                    control.checkpoint()
                    result = work(control)
                except Cancelled:
                    store.update(task.id, CANCELLED, error="cancelled", note="cancelled")
                    if audit:
                        audit.record("task_cancelled", goal=goal)
                    break
                except Exception as exc:
                    store.update(task.id, FAILED if attempt > retries else RUNNING, error=str(exc)[:300],
                                 note=f"attempt {attempt} failed: {exc}"[:200])
                    if audit:
                        audit.record("task_error", goal=goal, attempt=attempt, error=str(exc)[:200])
                    if attempt > retries:
                        break
                    if retry_delay:
                        time.sleep(retry_delay)
                    continue
                store.update(task.id, DONE, result=str(result)[:2000], error="", note="done")
                if audit:
                    audit.record("task_done", goal=goal)
                break
    finally:
        if registry is not None:
            registry.unregister(task.id)
    return store.get(task.id)
