"""Turning a goal into a task graph.

Three ways, cheapest first:
  1. a template for a goal NEO knows ("get ready for work", "wind down")
  2. a sentence with connectors ("do A, then B, and also C": then = in order, and = side by side)
  3. the local model proposes steps as JSON, and NEO keeps only the steps it can already understand

A plan only ever contains sentences NEO could run on its own, so it can never do more than you could ask for.
"""

import json
import re
import time
from typing import Callable

from neo.planner.graph import MAX_STEPS, PlanError, TaskGraph

_URGENT = re.compile(r"\b(?:urgent(?:ly)?|asap|right now|immediately|first thing)\b", re.I)
_BY = re.compile(r"\bby\s+(?P<when>\d{1,2}(?::\d{2})?\s*(?:am|pm)?|noon|midnight|tomorrow|tonight)\b", re.I)

# goal pattern -> steps (command, depends on step numbers, parallel_safe)
TEMPLATES: list[tuple[re.Pattern, list[tuple[str, list[int], bool]]]] = [
    (re.compile(r"\b(?:get ready for work|start (?:my|the) day|morning routine|good morning routine|begin my day)\b", re.I),
     [("brief me", [], True), ("battery level", [], True), ("list my timers", [], True), ("read my notes", [1], True)]),
    (re.compile(r"\b(?:wind down|end (?:my|the) day|wrap up (?:my|the) day|call it a day)\b", re.I),
     [("what did you do today", [], True), ("read my notes", [], True), ("mute", [1, 2], False)]),
    (re.compile(r"\b(?:health check|check (?:my )?(?:laptop|computer|system)|is everything ok(?:ay)?)\b", re.I),
     [("run a diagnostic", [], True), ("battery level", [], True)]),
    (re.compile(r"\b(?:prepare|get ready) for (?:my |an? |the )?interview\b", re.I),
     [("list my applications", [], True), ("find my resume", [], True), ("set a timer for 25 minutes", [1, 2], False),
      ("take a note interview preparation started", [1, 2], False)]),
]
_CONNECTORS = re.compile(r"\s*(?:,?\s*and then\s+|,?\s*after that\s+|,?\s*then\s+|;\s*)", re.I)
_ALSO = re.compile(r"\s*(?:,?\s*and also\s+|,?\s*while you(?:'re| are) at it\s+|,?\s*at the same time\s+)", re.I)


class Planner:
    """`understood(sentence)` says whether NEO can already run a sentence on its own: nothing else enters a plan."""

    def __init__(self, understood: Callable[[str], bool], llm=None, clock: Callable[[], float] = time.time):
        self.understood = understood
        self.llm = llm
        self.clock = clock

    # a sentence that begins with one of these words is a goal; "take a note start the morning routine" is a note, not a plan
    _GOAL_OPENERS = {"get", "start", "begin", "prepare", "wind", "wrap", "end", "check", "do", "run", "help", "is", "let's", "lets",
                     "good", "morning", "health", "call", "i", "it's", "its", "plan", "make", "my", "the", "time"}

    @classmethod
    def matches_template(cls, goal: str) -> bool:
        """Is this sentence one of the known goals ("get ready for work")? Then it is a plan even without the word "plan"."""
        words = goal.strip().lower().split()
        if not words or len(words) > 8 or words[0] not in cls._GOAL_OPENERS:
            return False
        return any(pattern.search(goal) for pattern, _ in TEMPLATES)

    def plan(self, goal: str) -> TaskGraph | None:
        goal = goal.strip().rstrip(".!")
        # "urgently" and "by 5 pm" describe the plan, they are not steps: take them out before breaking the goal down
        steps_text = re.sub(r"\s{2,}", " ", _BY.sub("", _URGENT.sub("", goal))).strip(" ,")
        graph = self._template(steps_text) or self._connected(steps_text) or self._from_model(steps_text)
        if graph is None:
            return None
        graph.goal = goal
        self._annotate(graph, goal)
        graph.validate()
        return graph

    # ------------------------------------------------------------------ 1. templates
    def _template(self, goal: str) -> TaskGraph | None:
        for pattern, steps in TEMPLATES:
            if pattern.search(goal):
                graph = TaskGraph(goal)
                for number, (command, deps, safe) in enumerate(steps, 1):
                    graph.add(command, id=f"s{number}", after=[f"s{d}" for d in deps], parallel_safe=safe)
                return graph
        return None

    # ------------------------------------------------------------------ 2. connectors
    def _connected(self, goal: str) -> TaskGraph | None:
        """"A, then B and also C": A first, then B and C side by side."""
        groups = [[p.strip() for p in _ALSO.split(chunk) if p.strip()] for chunk in _CONNECTORS.split(goal) if chunk.strip()]
        flat = [piece for group in groups for piece in group]
        if not 2 <= len(flat) <= MAX_STEPS or not all(self.understood(piece) for piece in flat):
            return None
        graph = TaskGraph(goal)
        previous: list[str] = []
        index = 0
        for group in groups:
            ids = []
            for piece in group:
                index += 1
                ids.append(graph.add(piece, id=f"s{index}", after=list(previous)).id)
            previous = ids
        return graph

    # ------------------------------------------------------------------ 3. the model proposes, NEO filters
    def _from_model(self, goal: str) -> TaskGraph | None:
        if self.llm is None:
            return None
        try:
            raw = self.llm.complete(_PLAN_SYSTEM, f"Goal: {goal}", max_tokens=220)
        except Exception:
            return None
        return self.parse_model_plan(goal, raw)

    def parse_model_plan(self, goal: str, raw: str) -> TaskGraph | None:
        """Accept a JSON list of {"do": sentence, "after": [numbers]}. Steps NEO does not understand are dropped, and
        so is anything that depended on them. Returns None if nothing usable is left."""
        match = re.search(r"\[.*\]", raw, re.S)
        if not match:
            return None
        try:
            items = json.loads(match.group(0))
        except ValueError:
            return None
        if not isinstance(items, list):
            return None
        graph = TaskGraph(goal)
        kept: dict[int, str] = {}
        for number, item in enumerate(items[:MAX_STEPS], 1):
            if not isinstance(item, dict) or not isinstance(item.get("do"), str):
                continue
            sentence = item["do"].strip()
            if not sentence or not self.understood(sentence):
                continue
            deps = [kept[d] for d in item.get("after", []) if isinstance(d, int) and d in kept]
            try:
                graph.add(sentence, id=f"s{number}", after=deps)
            except PlanError:
                continue
            kept[number] = f"s{number}"
        return graph if graph.steps else None

    # ------------------------------------------------------------------ priorities and deadlines
    def _annotate(self, graph: TaskGraph, goal: str) -> None:
        if _URGENT.search(goal):
            for step in graph.steps.values():
                step.priority = 2
        found = _BY.search(goal)
        if found:
            deadline = self._deadline(found.group("when"))
            if deadline:
                for step in graph.steps.values():
                    step.deadline = deadline

    def _deadline(self, when: str) -> float | None:
        now = self.clock()
        text = when.strip().lower()
        if text in ("tomorrow",):
            return now + 24 * 3600
        if text in ("tonight", "midnight"):
            lt = time.localtime(now)
            return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 23, 59, 0, 0, 0, -1))
        if text == "noon":
            lt = time.localtime(now)
            return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 12, 0, 0, 0, 0, -1))
        found = re.match(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", text)
        if not found:
            return None
        hour, minute, ampm = int(found.group(1)), int(found.group(2) or 0), found.group(3)
        if ampm == "pm" and hour < 12:
            hour += 12
        if ampm == "am" and hour == 12:
            hour = 0
        if hour > 23 or minute > 59:
            return None
        lt = time.localtime(now)
        target = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hour, minute, 0, 0, 0, -1))
        return target if target > now else target + 24 * 3600


_PLAN_SYSTEM = """You break a goal into a few simple computer steps. Reply with ONLY a JSON list, at most 6 items:
[{"do": "<one short command sentence>", "after": [<numbers of steps that must finish first>]}]
Use only commands like: brief me, battery level, set a timer for 10 minutes, take a note <text>, read my notes,
list my applications, find my resume, run a diagnostic, search the web for <topic>, open <website>, volume down.
Do not invent files or folders. If the goal needs nothing like that, reply []."""
