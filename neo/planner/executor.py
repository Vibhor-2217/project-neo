"""Running a task graph: in order, in parallel where that is safe, with retries, verification and a kill switch.

Every step is an ordinary sentence run through the same safety layer as if you had said it, so a plan can never do more
than you could ask for yourself. Steps that only read (the time, the battery) may run side by side; anything that changes
something runs alone.
"""

import contextvars
import re
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from typing import Callable

from neo.core import context
from neo.core.tasks import Cancelled, CancelRegistry, JobControl, TaskStore, run_task
from neo.planner.graph import CANCELLED, DONE, FAILED, RUNNING, SKIPPED, Step, TaskGraph

# What a result that did not work usually starts with (the orchestrator words its failures this way).
_FAILURE = re.compile(r"^(?:error|sorry|blocked|cancelled|i couldn't|i can't|i don't|i'm not sure|i didn't|dry run)", re.I)


def looks_failed(text: str) -> bool:
    return bool(_FAILURE.match(text.strip()))


@dataclass
class Report:
    goal: str
    graph: TaskGraph
    completed: bool            # every required step is done
    cancelled: bool = False
    seconds: float = 0.0

    def text(self) -> str:
        done, total = self.graph.progress()
        head = f"{'Done' if self.completed else 'Stopped'}: {self.goal} ({done} of {total} steps)."
        problems = [f"{s.id} {s.command}: {s.error or s.status}" for s in self.graph.steps.values() if s.status in (FAILED, SKIPPED, CANCELLED)]
        return head + ("\n" + "\n".join(problems) if problems else "")

    def spoken(self) -> str:
        done, total = self.graph.progress()
        if self.completed:
            return f"All {total} steps are done."
        if self.cancelled:
            return f"Stopped after {done} of {total} steps."
        failed = [s for s in self.graph.steps.values() if s.status == FAILED]
        return f"I finished {done} of {total} steps. " + (f"I could not do: {failed[0].command}." if failed else "")


class PlanExecutor:
    def __init__(self, runner: Callable[[str], object], store: TaskStore, registry: CancelRegistry | None = None,
                 audit=None, max_workers: int = 3, clock: Callable[[], float] = time.time):
        self.runner, self.store, self.registry, self.audit = runner, store, registry, audit
        self.max_workers, self.clock = max_workers, clock

    # ------------------------------------------------------------------ running
    def run(self, graph: TaskGraph, control: JobControl | None = None, agent: str = "planner") -> Report:
        graph.validate()
        control = control or JobControl()
        started = self.clock()
        name = f"plan:{graph.goal[:40]}"
        if self.registry is not None:
            self.registry.register(name, control)
        cancelled = False
        try:
            with context.acting(agent=agent), ThreadPoolExecutor(max_workers=self.max_workers) as pool:
                running: dict = {}
                lock = threading.Lock()
                while not graph.finished:
                    try:
                        control.checkpoint()
                    except Cancelled:
                        cancelled = True
                        break
                    for step in graph.blocked():
                        step.status, step.error = SKIPPED, "a step it needs did not finish"
                    with lock:
                        busy = {sid for sid in running.values()}
                    ready = [s for s in graph.ready() if s.id not in busy]
                    if not ready and not running:
                        break
                    for step in ready:
                        exclusive_running = any(not graph.steps[sid].parallel_safe for sid in busy)
                        if exclusive_running or len(running) >= self.max_workers:
                            break
                        if not step.parallel_safe and running:
                            break                                   # a step that changes something waits for the others
                        step.status = RUNNING
                        future = pool.submit(contextvars.copy_context().run, self._run_step, step, control, agent)
                        running[future] = step.id
                        busy.add(step.id)
                        if not step.parallel_safe:
                            break
                    if running:
                        finished, _ = wait(list(running), timeout=0.05, return_when=FIRST_COMPLETED)
                        for future in finished:
                            running.pop(future)
                            future.result()
                if cancelled:
                    for future in running:
                        future.cancel()
        finally:
            if self.registry is not None:
                self.registry.unregister(name)
        if cancelled:
            for step in graph.steps.values():
                if step.status in ("pending", RUNNING):
                    step.status, step.error = CANCELLED, "stand down"
        completed = all(s.status == DONE or (s.optional and s.status != RUNNING) for s in graph.steps.values())
        if self.audit:
            self.audit.record("plan_finished", goal=graph.goal, completed=completed, cancelled=cancelled,
                              steps={s.id: s.status for s in graph.steps.values()})
        return Report(graph.goal, graph, completed, cancelled, self.clock() - started)

    def _run_step(self, step: Step, control: JobControl, agent: str) -> None:
        step.started = self.clock()

        def work(job: JobControl) -> str:
            job.checkpoint()
            response = self.runner(step.command)
            text = getattr(response, "display", None)
            text = text if text is not None else str(response)
            if looks_failed(text):
                raise RuntimeError(text[:160])
            if step.expect and step.expect.lower() not in text.lower():
                raise RuntimeError(f"the result did not contain '{step.expect}'")       # self-verification against the goal
            if step.verify is not None and not step.verify(text):
                raise RuntimeError("the result did not pass its check")
            return text

        record = run_task(self.store, step.command, work, agent=agent, kind="plan_step", retries=step.retries,
                          control=control, audit=self.audit, parent="")
        step.finished = self.clock()
        step.result = record.result
        if record.status == "done":
            step.status = DONE
        elif record.status == "cancelled":
            step.status, step.error = CANCELLED, "stand down"
        else:
            step.status, step.error = FAILED, record.error
