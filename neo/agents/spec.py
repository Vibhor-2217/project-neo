"""What an agent is: a name, a purpose, the exact tools it may use, and a plan for a goal. Plain data and plain code, no language model."""

import threading
from dataclasses import dataclass, field
from typing import Callable


@dataclass
class Step:
    tool: str
    args: dict = field(default_factory=dict)
    note: str = ""


class SharedContext:
    """What the agents on one job have learned so far. Thread-safe. Later agents read what earlier ones wrote."""

    def __init__(self):
        self._data: dict[tuple[str, str], str] = {}
        self._lock = threading.Lock()

    def put(self, agent: str, key: str, value: str) -> None:
        with self._lock:
            self._data[(agent, key)] = value

    def get(self, agent: str, key: str = "") -> str:
        with self._lock:
            if key:
                return self._data.get((agent, key), "")
            return "\n".join(v for (a, _), v in self._data.items() if a == agent)

    def snapshot(self) -> dict[str, str]:
        with self._lock:
            return {f"{a}.{k}": v for (a, k), v in self._data.items()}


@dataclass(frozen=True)
class AgentSpec:
    name: str
    role: str
    tools: frozenset                              # the only tools this agent may call
    keywords: tuple = ()                          # words in a goal that call for this agent
    after: tuple = ()                             # agents whose results this one wants first, when they are on the job
    plan: Callable[[str, SharedContext], list[Step]] = lambda goal, shared: []
    max_steps: int = 6


@dataclass
class StepResult:
    tool: str
    args: dict
    status: str                                    # done | error | refused | needs_approval | dry_run
    text: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "done"


@dataclass
class AgentResult:
    agent: str
    steps: list[StepResult]
    summary: str
    task_id: str = ""
    cancelled: bool = False

    @property
    def ok(self) -> bool:
        return bool(self.steps) and all(s.status in ("done", "dry_run") for s in self.steps) and not self.cancelled


@dataclass
class QAResult:
    passed: bool
    issues: list[str]
    checked: int


@dataclass
class Report:
    task_id: str
    goal: str
    agents: list[str]
    results: list[AgentResult]
    proposals: list[str]
    qa: QAResult | None
    display: str
    spoken: str
    cancelled: bool = False
