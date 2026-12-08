"""Proposals: what NEO thinks could be better, why (the evidence), and what to change. A proposal is a file for you to read.

NEO cannot apply a code change. A proposal about code carries text for a person to apply. Only a proposal that changes a personal preference
(which model to use) has a `change` that NEO may apply, and only when you accept it.
"""

import json
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from neo.improve.analyze import Analysis

CATEGORIES = ("phrase", "tool", "asking", "speed", "model", "stability", "hearing")
STATUSES = ("proposed", "accepted", "rejected", "rolled_back")
MIN_PHRASE_REPEATS = 2


@dataclass
class Proposal:
    id: str
    title: str
    category: str
    summary: str
    evidence: list[str]
    suggestion: str                               # for a person to read and, if they agree, do
    risk: str = "low"
    change: dict | None = None                    # a preference NEO may set on acceptance, e.g. {"ollama_model": "llama3.2:3b"}
    fingerprint: str = ""
    status: str = "proposed"
    created: float = field(default_factory=time.time)
    decided: float = 0.0
    benchmark: dict | None = None


class ProposalStore:
    def __init__(self, folder: Path, clock: Callable[[], float] = time.time):
        self.folder, self.clock = Path(folder), clock
        self._items: dict[str, Proposal] = {}
        self._load()

    def _load(self) -> None:
        if not self.folder.exists():
            return
        for file in sorted(self.folder.glob("*.json")):
            try:
                p = Proposal(**json.loads(file.read_text(encoding="utf-8")))
                self._items[p.id] = p
            except (OSError, ValueError, TypeError):
                continue

    def save(self, p: Proposal) -> None:
        self._items[p.id] = p
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / f"{p.id}.json").write_text(json.dumps(asdict(p), indent=1), encoding="utf-8")
        (self.folder / f"{p.id}.md").write_text(render(p), encoding="utf-8")

    def add(self, **fields) -> Proposal | None:
        """Add a new proposal unless an open or accepted one about the same thing exists (a rejected one may come back with new evidence)."""
        fp = fields.get("fingerprint", "")
        if fp and any(p.fingerprint == fp and p.status in ("proposed", "accepted") for p in self._items.values()):
            return None
        if fields.get("category") not in CATEGORIES:
            raise ValueError("unknown category")
        p = Proposal(id=uuid.uuid4().hex[:6], created=self.clock(), **fields)
        self.save(p)
        return p

    def all(self, status: str | None = None) -> list[Proposal]:
        items = sorted(self._items.values(), key=lambda p: p.created)
        return [p for p in items if status is None or p.status == status]

    def numbered(self) -> list[Proposal]:
        """What a person sees: "1.", "2." ... the open ones first."""
        return self.all("proposed") + [p for p in self.all() if p.status != "proposed"]

    def get(self, key: str) -> Proposal | None:
        key = str(key).strip().lower()
        if key.isdigit() and 1 <= int(key) <= len(self.numbered()):
            return self.numbered()[int(key) - 1]
        return self._items.get(key)

    def decide(self, p: Proposal, status: str) -> Proposal:
        if status not in STATUSES:
            raise ValueError("unknown status")
        p.status, p.decided = status, self.clock()
        self.save(p)
        return p


def render(p: Proposal) -> str:
    lines = [f"# {p.title}", "", f"Category: {p.category}   Risk: {p.risk}   Status: {p.status}", "", p.summary, "", "## Evidence", ""]
    lines += [f"- {e}" for e in p.evidence] or ["- (none)"]
    lines += ["", "## What to change", "", p.suggestion, ""]
    if p.change:
        lines += ["## What NEO may change itself if you accept", "", "Only this personal preference, with a saved copy of data/settings.json first (so it can be rolled back):", "",
                  f"    {json.dumps(p.change)}", ""]
    else:
        lines += ["NEO cannot make this change itself. It does not edit its own code, rules or limits.", ""]
    if p.benchmark:
        lines += ["## Benchmark", "", f"    {json.dumps(p.benchmark)}", ""]
    return "\n".join(lines)


# ---- turning an analysis into proposals --------------------------------------------------------------------------------------------------

def generate(store: ProposalStore, analysis: Analysis, current: dict | None = None) -> list[Proposal]:
    """Rule-based proposals from the analysis. Each one cites the numbers it came from."""
    made: list[Proposal | None] = []

    def add(**kw):
        made.append(store.add(**kw))

    repeated = [(s, n) for s, n in analysis.not_understood.most_common(8) if n >= MIN_PHRASE_REPEATS]
    for sentence, n in repeated[:3]:
        add(title=f"Teach NEO the phrase: \"{sentence[:60]}\"", category="phrase", fingerprint=f"phrase:{sentence}",
            summary=f"You said this {n} times and NEO did not know what to do.",
            evidence=[f"\"{sentence}\" was answered with a clarifying question {n} times"],
            suggestion=f"Decide what \"{sentence}\" should do. If it maps to an existing tool, add a pattern for it in the matching file under neo/brain/ (the *_skills.py files) "
                       "and add the sentence to the understanding benchmark so it stays fixed. NEO cannot edit its own code.")
    for name, s in analysis.tools.items():
        if s.calls >= 3 and s.failure_rate >= 0.3:
            top = s.errors.most_common(1)[0][0] if s.errors else "no error text recorded"
            add(title=f"{name} fails often", category="tool", fingerprint=f"tool:{name}", risk="medium",
                summary=f"{name} failed {s.failed} of {s.calls} times ({s.failure_rate:.0%}).",
                evidence=[f"{s.failed} failures out of {s.calls} calls", f"most common error: {top}"],
                suggestion=f"Look at how {name} fails (the error above) and fix its cause, or make its message clearer. Add a test that reproduces it.")
        if s.cancelled >= 3 and s.decline_rate >= 0.5:
            add(title=f"You often say no to {name}", category="asking", fingerprint=f"asking:{name}",
                summary=f"NEO asked before {name} and you declined {s.cancelled} of {s.cancelled + s.ok} times.",
                evidence=[f"{s.cancelled} declined, {s.ok} approved"],
                suggestion=f"The question for {name} may be unclear, or NEO may be guessing the wrong target. Improve the wording of its confirmation question. "
                           "Do NOT remove the confirmation: approval tiers are a safety rule.")
        if len(s.seconds) >= 5 and s.p90() > 5.0:
            add(title=f"{name} is slow", category="speed", fingerprint=f"speed:{name}", summary=f"The slowest tenth of {name} calls took over {s.p90():.1f} seconds.",
                evidence=[f"{len(s.seconds)} calls, median {sorted(s.seconds)[len(s.seconds) // 2]:.1f}s, 90th percentile {s.p90():.1f}s"],
                suggestion=f"Find what {name} waits for (a network call, a model, a scan) and cache it, give it a timeout, or tell the user it is working.")
    if sum(analysis.misheard.values()) >= 3:
        add(title="Speech recognition is often unsure", category="hearing", fingerprint="hearing", summary=f"NEO was unsure what you said {sum(analysis.misheard.values())} times.",
            evidence=[f"\"{s[:50]}\" x{n}" for s, n in analysis.misheard.most_common(3)],
            suggestion="Run `python -m neo.audio_check` to re-pick the microphone, try the larger speech model (`whisper_model`), and add words it mishears to your vocabulary.")
    if analysis.chat_failures >= 3:
        add(title="The language model failed to answer", category="stability", fingerprint="chat", risk="medium",
            summary=f"The chat model failed {analysis.chat_failures} times.", evidence=[f"{analysis.chat_failures} chat fallbacks in the audit log"],
            suggestion="Check that Ollama is running and the model is loaded (the dashboard's Models tab). If it keeps happening, check graphics memory.")
    if analysis.repeated_answers >= 3:
        add(title="NEO repeats itself", category="stability", fingerprint="repeat", summary=f"NEO gave the same answer to a different question {analysis.repeated_answers} times.",
            evidence=[f"{analysis.repeated_answers} repeated answers caught by the verifier"], suggestion="Look at the sentences before each repeat in the audit log and add a distinct reply or phrase for them.")
    return [p for p in made if p is not None]


def propose_models(store: ProposalStore, recommendations: dict, current: dict) -> list[Proposal]:
    """One proposal per task where a different installed model scored clearly better in the benchmark."""
    made = []
    for task, rec in recommendations.items():
        role = {"classify": "chat", "chat": "chat", "summarise": "chat", "vision": "vision"}.get(task)
        key = "ollama_model" if role == "chat" else "vision_model" if role == "vision" else None
        if key is None or rec["model"] == current.get(key) or rec["margin"] < 0.1:
            continue
        p = store.add(title=f"Use {rec['model']} for {task}", category="model", fingerprint=f"model:{task}:{rec['model']}", risk="low",
                      summary=f"In the benchmark {rec['model']} scored {rec['score']:.0%} on {task} (next best: {rec['runner_up']:.0%}) and answered in {rec['seconds']:.1f}s.",
                      evidence=[rec["reason"]], suggestion=f"Switch the {role} model to {rec['model']}. You can also do this yourself on the dashboard's Models tab.",
                      change={key: rec["model"]}, benchmark=rec)
        if p:
            made.append(p)
    return made
