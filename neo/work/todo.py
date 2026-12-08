"""Tasks with deadlines, habits with streaks, and goals with progress. Plain files in data/, readable and editable by you."""

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable


class _Store:
    def __init__(self, path: Path | None):
        self.path = Path(path) if path else None

    def _save(self, items: list) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps([asdict(i) for i in items]), encoding="utf-8")

    def _load(self, cls) -> list:
        if not self.path:
            return []
        try:
            return [cls(**raw) for raw in json.loads(self.path.read_text(encoding="utf-8"))]
        except (OSError, ValueError, TypeError):
            return []


# ---- tasks -----------------------------------------------------------------------------------------------------------------------

@dataclass
class Task:
    title: str
    due: str = ""                      # ISO date or datetime, or ""
    priority: int = 5                  # 1 urgent .. 9 whenever
    project: str = ""
    done: bool = False
    created: str = ""
    done_at: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:6])

    def due_at(self) -> datetime | None:
        return datetime.fromisoformat(self.due) if self.due else None

    def deadline(self) -> datetime | None:
        """When the task becomes late. A date with no time (stored as midnight) runs to the end of that day."""
        due = self.due_at()
        if due and (due.hour, due.minute, due.second) == (0, 0, 0):
            return due + timedelta(days=1)
        return due


class TaskList(_Store):
    def __init__(self, path: Path | None = None, now: Callable[[], datetime] = datetime.now):
        super().__init__(path)
        self.now = now
        self.tasks: list[Task] = self._load(Task)

    def add(self, title: str, due: datetime | None = None, priority: int = 5, project: str = "") -> Task:
        title = title.strip().rstrip(".")
        if not title:
            raise ValueError("what is the task?")
        task = Task(title, due.isoformat() if due else "", max(1, min(9, priority)), project, created=self.now().isoformat())
        self.tasks.append(task)
        self._save(self.tasks)
        return task

    def find(self, key: str) -> Task | None:
        key = key.lower().strip()
        open_tasks = [t for t in self.tasks if not t.done]
        return next((t for t in open_tasks if key in (t.id, t.title.lower())), None) or next((t for t in open_tasks if key and key in t.title.lower()), None)

    def complete(self, key: str) -> Task | None:
        task = self.find(key)
        if task:
            task.done, task.done_at = True, self.now().isoformat()
            self._save(self.tasks)
        return task

    def remove(self, key: str) -> Task | None:
        task = self.find(key)
        if task:
            self.tasks.remove(task)
            self._save(self.tasks)
        return task

    def open(self) -> list[Task]:
        """Open tasks, most pressing first: overdue, then by due date, then priority."""
        far = datetime.max
        return sorted((t for t in self.tasks if not t.done), key=lambda t: (t.due_at() or far, t.priority))

    def overdue(self) -> list[Task]:
        now = self.now()
        return [t for t in self.open() if t.deadline() and t.deadline() < now]

    def due_within(self, days: int) -> list[Task]:
        now = self.now()
        return [t for t in self.open() if t.deadline() and now <= t.deadline() and t.due_at() <= now + timedelta(days=days)]

    def done_since(self, since: datetime) -> list[Task]:
        return [t for t in self.tasks if t.done and t.done_at and datetime.fromisoformat(t.done_at) >= since]


# ---- habits ----------------------------------------------------------------------------------------------------------------------

@dataclass
class Habit:
    name: str
    cadence: str = "daily"             # "daily" or "weekly"
    checkins: list[str] = field(default_factory=list)      # ISO dates
    created: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:6])


class HabitTracker(_Store):
    def __init__(self, path: Path | None = None, today: Callable[[], date] = date.today):
        super().__init__(path)
        self.today = today
        self.habits: list[Habit] = self._load(Habit)

    def add(self, name: str, cadence: str = "daily") -> Habit:
        name = name.strip().lower()
        existing = self.find(name)
        if existing:
            return existing
        habit = Habit(name, cadence if cadence in ("daily", "weekly") else "daily", created=self.today().isoformat())
        self.habits.append(habit)
        self._save(self.habits)
        return habit

    def find(self, name: str) -> Habit | None:
        name = name.strip().lower()
        return next((h for h in self.habits if h.name == name), None) or next((h for h in self.habits if name and name in h.name), None)

    def check_in(self, name: str) -> Habit | None:
        habit = self.find(name)
        if habit and self.today().isoformat() not in habit.checkins:
            habit.checkins.append(self.today().isoformat())
            self._save(self.habits)
        return habit

    def streak(self, habit: Habit) -> int:
        """Days (or weeks) in a row up to today, counting yesterday as still alive if today is not done yet."""
        days = {date.fromisoformat(d) for d in habit.checkins}
        step = timedelta(days=1 if habit.cadence == "daily" else 7)
        cursor = self.today()
        if cursor not in days and (habit.cadence == "daily" or not any(cursor - timedelta(days=k) in days for k in range(7))):
            cursor -= step
        count = 0
        while any(cursor - timedelta(days=k) in days for k in range(1 if habit.cadence == "daily" else 7)):
            count += 1
            cursor -= step
        return count

    def due_today(self) -> list[Habit]:
        today = self.today()
        out = []
        for h in self.habits:
            if h.cadence == "daily" and today.isoformat() not in h.checkins:
                out.append(h)
            elif h.cadence == "weekly" and not any((today - timedelta(days=k)).isoformat() in h.checkins for k in range(7)):
                out.append(h)
        return out


# ---- goals -----------------------------------------------------------------------------------------------------------------------

@dataclass
class Goal:
    title: str
    target: float = 100.0
    progress: float = 0.0
    unit: str = "percent"
    deadline: str = ""
    created: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:6])

    @property
    def fraction(self) -> float:
        return min(1.0, self.progress / self.target) if self.target else 0.0


class GoalBook(_Store):
    def __init__(self, path: Path | None = None, today: Callable[[], date] = date.today):
        super().__init__(path)
        self.today = today
        self.goals: list[Goal] = self._load(Goal)

    def add(self, title: str, target: float = 100.0, unit: str = "percent", deadline: date | None = None) -> Goal:
        if not title.strip():
            raise ValueError("what is the goal?")
        if float(target) <= 0:
            raise ValueError("a goal needs a target above zero")
        goal = Goal(title.strip(), float(target), 0.0, unit, deadline.isoformat() if deadline else "", self.today().isoformat())
        self.goals.append(goal)
        self._save(self.goals)
        return goal

    def find(self, key: str) -> Goal | None:
        key = key.lower().strip()
        return next((g for g in self.goals if key in (g.id, g.title.lower())), None) or next((g for g in self.goals if key and key in g.title.lower()), None)

    def update(self, key: str, amount: float, add: bool = True) -> Goal | None:
        goal = self.find(key)
        if goal:
            goal.progress = max(0.0, goal.progress + amount if add else amount)
            self._save(self.goals)
        return goal

    def status(self, goal: Goal) -> str:
        pct = goal.fraction * 100
        text = f"{goal.title}: {goal.progress:g} of {goal.target:g} {goal.unit} ({pct:.0f}%)"
        if goal.deadline:
            left = (date.fromisoformat(goal.deadline) - self.today()).days
            pace = "on track" if left >= 0 and goal.fraction >= 1 - left / max((date.fromisoformat(goal.deadline) - date.fromisoformat(goal.created)).days, 1) - 0.05 else "behind"
            text += f", {left} days left" + (f", {pace}" if left >= 0 else ", overdue")
        return text
