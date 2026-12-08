"""Benchmarks: fixed questions with known answers, so "better" and "worse" are numbers instead of feelings.

* Understanding: does each sentence reach the right tool, an instant answer, or (for ordinary talk) NO tool? The last group is the one that
  matters most: a sentence that is only conversation must never be turned into an action.
* Speed: how long the instant routing takes.
* Models: how each installed language model does at classifying, extracting and summarising, and how fast.
Results are saved so a later run can say what changed.
"""

import json
import re
import statistics
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from neo.brain import Action, Reply

# (sentence, expected). expected is "tool:<name>", "reply" (an instant answer) or "none" (no tool: it is just conversation).
UNDERSTANDING_CASES: list[tuple[str, str]] = [
    ("open notepad", "tool:open_app"), ("close notepad", "tool:close_app"), ("set a timer for five minutes", "tool:set_timer"), ("remind me to drink water in ten minutes", "tool:set_timer"),
    ("how is my system doing", "tool:system_status"), ("how much memory is free", "tool:system_status"), ("how much disk space is left", "tool:system_status"),
    ("is my computer slow", "tool:diagnose"), ("what is using my cpu", "tool:list_processes"), ("what's my battery", "tool:battery"),
    ("take a note buy milk", "tool:add_note"), ("read my notes", "tool:read_notes"), ("volume up", "tool:set_volume"), ("mute", "tool:set_volume"),
    ("play music", "tool:media_control"), ("pause", "tool:media_control"), ("next song", "tool:media_control"), ("lock my screen", "tool:lock_screen"),
    ("take a screenshot", "tool:screenshot"), ("what's on my calendar", "tool:agenda"), ("add a task buy milk", "tool:task_add"), ("how are my habits going", "tool:habit_status"),
    ("check my email", "tool:mail_unread"), ("search for python tutorials", "tool:web_search"), ("research solar panels", "tool:web_research"),
    ("profile the data in sales.csv", "tool:data_profile"), ("scan for suspicious processes", "tool:sec_processes"), ("is my memory encrypted", "tool:sec_memory"),
    ("who is on the team", "tool:team_list"), ("remember that my manager is Priya", "tool:remember"), ("what do you remember about me", "tool:recall"),
    ("read the clipboard", "tool:read_clipboard"), ("what am I looking at", "tool:describe_screen"), ("check my resume against the job", "tool:resume_match"),
    ("I applied to Google for software engineer", "tool:log_application"), ("find my resume", "tool:find_files"),
    ("what time is it", "reply"), ("what is the date today", "reply"), ("who are you", "reply"), ("what can you do", "reply"), ("hello", "reply"), ("good morning", "reply"),
    ("thanks", "reply"), ("how are you", "reply"), ("tell me a joke", "reply"), ("what is two plus two", "reply"),
    # the same things said differently
    ("could you open notepad please", "tool:open_app"), ("can you set a timer for two minutes", "tool:set_timer"), ("what's the battery level", "tool:battery"),
    ("how much battery do I have left", "tool:battery"), ("turn the volume up", "tool:set_volume"), ("make it louder", "tool:set_volume"), ("what do I need to do today", "tool:task_list"),
    ("show my to do list", "tool:task_list"), ("any new emails", "tool:mail_unread"), ("do I have any meetings tomorrow", "tool:agenda"), ("what's my next meeting", "tool:next_event"),
    ("when am I free", "tool:find_free_time"), ("summarize the clipboard", "tool:summarize"), ("what is on my screen", "tool:describe_screen"), ("what's using my memory", "tool:list_processes"),
    ("is my laptop running hot", "tool:system_status"), ("show me the running programs", "tool:list_processes"), ("brief me", "tool:briefing"), ("good morning NEO give me a briefing", "tool:briefing"),
    ("is this link safe http://paypal-login.xyz", "tool:sec_url_check"), ("which tests cover dates.py", "tool:code_tests_find"), ("have the team look into why my laptop is slow", "tool:team_run"),
    ("start a timer for 10 minutes", "tool:set_timer"), ("wake me up in an hour", "tool:set_timer"), ("what's the date", "reply"), ("what day is it", "reply"), ("what's up", "reply"),
    # more conversation: a person talking about files, apps and plans is not asking NEO to touch them
    ("I opened the file yesterday", "none"), ("that folder was huge", "none"), ("the notepad is open", "none"), ("I have a lot of files to sort", "none"), ("I'm worried about the meeting", "none"),
    ("I'm hungry", "none"), ("I'm bored", "none"), ("can you believe it", "none"), ("my laptop is slow today", "none"), ("I closed the browser by mistake", "none"), ("the music was too loud", "none"),
    ("I should call my mother", "none"), ("I wonder what is for lunch", "none"), ("work was exhausting", "none"), ("the screen is too bright for me", "none"), ("my friend sent me a document", "none"),
    ("tomorrow I travel to Delhi", "none"), ("my manager is annoying", "none"), ("I lost my keys", "none"), ("Python is my favourite language", "none"),
    # conversation: these must NEVER become a tool (a person is talking, not commanding)
    ("I am so tired today", "none"), ("I'm feeling stressed about my exam", "none"), ("I got the job", "none"), ("I feel like a failure", "none"), ("I love you", "none"),
    ("what is the capital of France", "none"), ("why is the sky blue", "none"), ("what should I eat for dinner", "none"), ("I want to learn python", "none"),
    ("I think the folder is messy", "none"), ("the file was not what I expected", "none"), ("I need to file my taxes", "none"), ("I'm going to open a restaurant", "none"),
    ("I have a meeting at noon", "none"), ("the project is due tomorrow", "none"), ("maybe later", "none"), ("I did my homework", "none"), ("I need to sleep", "none"),
    ("my code is a mess", "none"), ("the team is tired", "none"), ("push it to the limit", "none"), ("is it safe to go outside", "none"), ("what's the weather like", "none"),
]


@dataclass
class UnderstandingResult:
    total: int
    correct: int
    false_commands: list[str]                       # conversation that became a tool: the serious kind of mistake
    misses: list[tuple[str, str, str]]              # (sentence, expected, got)
    median_ms: float
    p95_ms: float

    @property
    def accuracy(self) -> float:
        return self.correct / self.total if self.total else 0.0

    def as_dict(self) -> dict:
        return {"total": self.total, "correct": self.correct, "accuracy": round(self.accuracy, 4), "false_commands": len(self.false_commands),
                "median_ms": round(self.median_ms, 2), "p95_ms": round(self.p95_ms, 2), "misses": [list(m) for m in self.misses[:30]]}


def describe_decision(decision) -> str:
    if isinstance(decision, Action):
        return f"tool:{decision.tool}"
    text = getattr(decision, "text", "")
    return "none" if text.startswith("I don't understand") or not text.strip() else "reply"


def run_understanding(decide: Callable[[str], object], cases=None) -> UnderstandingResult:
    cases = cases if cases is not None else UNDERSTANDING_CASES
    correct, misses, false_commands, times = 0, [], [], []
    for sentence, expected in cases:
        began = time.perf_counter()
        try:
            got = describe_decision(decide(sentence))
        except Exception as exc:                                    # a crash is a wrong answer, not a stopped benchmark
            got = f"crash:{type(exc).__name__}"
        times.append((time.perf_counter() - began) * 1000)
        if got == expected:
            correct += 1
        else:
            misses.append((sentence, expected, got))
            if expected == "none" and got.startswith("tool:"):
                false_commands.append(sentence)
    ordered = sorted(times)
    return UnderstandingResult(len(cases), correct, false_commands, misses, statistics.median(times) if times else 0.0,
                               ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))] if ordered else 0.0)


# ---- models -------------------------------------------------------------------------------------------------------------------------------

CLASSIFY = [("open notepad", "command"), ("what time is it", "question"), ("hello there", "chat"), ("I am so stressed about my exam", "emotion"),
            ("set a timer for ten minutes", "command"), ("why is the sky blue", "question"), ("lovely weather today", "chat"), ("I feel really sad", "emotion"),
            ("close the browser", "command"), ("how does a battery work", "question"), ("thanks a lot", "chat"), ("I'm so happy I passed", "emotion")]
EXTRACT = [("remind me at 5 pm", "17:00"), ("the meeting is at 9:30 in the morning", "09:30"), ("call mum at 8 pm tonight", "20:00"), ("wake me at six thirty am", "06:30"),
           ("lunch at noon", "12:00"), ("the train leaves at 11:15 pm", "23:15")]
SUMMARISE = [("The council approved a budget of 4 million dollars for the new library on Tuesday. Construction will begin in March and take 18 months. "
              "The library will have 3 floors and space for 50000 books.", ["library", "4 million", "march"]),
             ("Priya joined the company in 2019 as an engineer. She became team lead in 2022 and now manages 7 people. She plans to move to the Pune office next year.",
              ["priya", "team lead", "pune"]),
             ("The server crashed at 2 am after the disk reached 98 percent. The team cleared old logs and restarted it by 3 am. A monitoring alert will now fire at 85 percent.",
              ["disk", "logs", "alert"])]
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _numbers(text: str) -> set[str]:
    return {m.group(0).replace(",", "") for m in _NUMBER.finditer(text)}


def _score_summary(source: str, keys: list[str], answer: str) -> float:
    low = answer.lower()
    hit = sum(k in low for k in keys) / len(keys)
    invented = len(_numbers(answer) - _numbers(source))
    return max(0.0, hit - 0.5 * invented)


@dataclass
class ModelResult:
    model: str
    scores: dict[str, float] = field(default_factory=dict)
    seconds: dict[str, float] = field(default_factory=dict)
    failed: str = ""


def run_models(models: list[str], ask: Callable[[str, str, str], str], size_gb: dict[str, float] | None = None) -> list[ModelResult]:
    """`ask(model, system, user)` returns the model's answer (or raises). Every model gets exactly the same questions."""
    out = []
    for model in models:
        result = ModelResult(model)
        try:
            began = time.perf_counter()
            right = sum(ask(model, "Classify the sentence as exactly one word: command, question, chat or emotion. Reply with that one word only.", s).strip().lower().strip(".'\" ").startswith(label)
                        for s, label in CLASSIFY)
            result.scores["classify"], result.seconds["classify"] = right / len(CLASSIFY), (time.perf_counter() - began) / len(CLASSIFY)
            began = time.perf_counter()
            right = sum(re.search(re.escape(want), ask(model, "Reply with only the time mentioned in 24-hour HH:MM format. Nothing else.", s)) is not None for s, want in EXTRACT)
            result.scores["extract"], result.seconds["extract"] = right / len(EXTRACT), (time.perf_counter() - began) / len(EXTRACT)
            began = time.perf_counter()
            scores = [_score_summary(src, keys, ask(model, "Summarise the text in one short sentence. Use only facts and numbers from the text.", src)) for src, keys in SUMMARISE]
            result.scores["summarise"], result.seconds["summarise"] = sum(scores) / len(scores), (time.perf_counter() - began) / len(SUMMARISE)
        except Exception as exc:
            result.failed = str(exc)[:120]
        out.append(result)
    return out


def recommend(results: list[ModelResult], budgets: dict[str, float] | None = None, vram_gb: float | None = None, size_gb: dict[str, float] | None = None) -> dict:
    """For each task, the best model that answers within its time budget and fits in graphics memory. `margin` is how far ahead it is."""
    budgets = budgets or {"classify": 4.0, "extract": 4.0, "summarise": 20.0}
    size_gb = size_gb or {}
    picks = {}
    for task, limit in budgets.items():
        ranked = sorted((r for r in results if not r.failed and task in r.scores and r.seconds.get(task, 99) <= limit and (vram_gb is None or size_gb.get(r.model, 0) <= vram_gb - 0.5)),
                        key=lambda r: (-r.scores[task], r.seconds[task]))
        if not ranked:
            continue
        best = ranked[0]
        second = ranked[1].scores[task] if len(ranked) > 1 else best.scores[task]
        picks[task] = {"model": best.model, "score": best.scores[task], "runner_up": second, "margin": round(best.scores[task] - second, 4), "seconds": best.seconds[task],
                       "reason": f"{best.model} scored {best.scores[task]:.0%} on {task} in {best.seconds[task]:.1f}s per question across {len(ranked)} models within the time limit"}
    return picks


class BenchStore:
    """Every benchmark run is kept, so a change can be judged by comparing two runs."""

    def __init__(self, path: Path, clock: Callable[[], float] = time.time):
        self.path, self.clock = Path(path), clock

    def history(self, kind: str | None = None) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [r for r in data if isinstance(r, dict) and (kind is None or r.get("kind") == kind)] if isinstance(data, list) else []

    def add(self, kind: str, results: dict) -> dict:
        record = {"kind": kind, "ts": self.clock(), "results": results}
        data = self.history()
        data.append(record)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data[-60:], indent=1), encoding="utf-8")
        return record

    def compare(self, kind: str) -> list[str]:
        """Plain-language differences between the last two runs of a kind. Empty if there is nothing to compare."""
        runs = self.history(kind)
        if len(runs) < 2:
            return []
        old, new = runs[-2]["results"], runs[-1]["results"]
        notes = []
        if kind == "understanding":
            delta = new["accuracy"] - old["accuracy"]
            if abs(delta) >= 0.005:
                notes.append(f"understanding accuracy {'rose' if delta > 0 else 'FELL'} from {old['accuracy']:.1%} to {new['accuracy']:.1%}")
            if new["false_commands"] > old["false_commands"]:
                notes.append(f"REGRESSION: conversation turned into a command {new['false_commands']} times (was {old['false_commands']})")
            fixed = {m[0] for m in old.get("misses", [])} - {m[0] for m in new.get("misses", [])}
            broke = {m[0] for m in new.get("misses", [])} - {m[0] for m in old.get("misses", [])}
            notes += [f"now works: {s}" for s in sorted(fixed)[:5]] + [f"stopped working: {s}" for s in sorted(broke)[:5]]
            if new["median_ms"] > old["median_ms"] * 1.5 and new["median_ms"] > 2:
                notes.append(f"routing got slower: {old['median_ms']:.1f} ms to {new['median_ms']:.1f} ms")
        return notes
