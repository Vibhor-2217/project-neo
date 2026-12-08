"""Ties the pieces together: look at the record, benchmark, write proposals, apply an accepted preference, roll it back."""

from pathlib import Path
from typing import Callable

from neo.improve import analyze as analysis_module
from neo.improve import bench
from neo.improve.changes import ChangeError, ChangeLog
from neo.improve.proposals import Proposal, ProposalStore, generate, propose_models


class ImproveError(Exception):
    """A readable reason a self-improvement step was refused."""


class Improver:
    def __init__(self, data_dir: Path, audit_path: Path, settings, decide: Callable[[str], object], list_models: Callable[[], list[dict]] | None = None,
                 ask_model: Callable[[str, str, str], str] | None = None, llm=None, audit=None, vram_gb: float | None = None):
        self.data_dir, self.audit_path, self.settings, self.decide = Path(data_dir), Path(audit_path), settings, decide
        self.list_models, self.ask_model, self.llm, self.audit, self.vram_gb = list_models, ask_model, llm, audit, vram_gb
        self.proposals = ProposalStore(self.data_dir / "proposals")
        self.bench = bench.BenchStore(self.data_dir / "benchmarks.json")
        self.changes = ChangeLog(self.data_dir, settings)

    def _log(self, event: str, **data) -> None:
        if self.audit:
            self.audit.record(event, source="improve", **data)

    # ---- looking -----------------------------------------------------------------------------------------------------------------------
    def report(self, days: int = 14) -> analysis_module.Analysis:
        return analysis_module.analyze(analysis_module.read_audit(self.audit_path, days), days)

    def benchmark_understanding(self) -> tuple[bench.UnderstandingResult, list[str]]:
        result = bench.run_understanding(self.decide)
        self.bench.add("understanding", result.as_dict())
        self._log("benchmark", kind="understanding", accuracy=round(result.accuracy, 4), false_commands=len(result.false_commands))
        return result, self.bench.compare("understanding")

    def benchmark_models(self, only: list[str] | None = None) -> dict:
        if self.list_models is None or self.ask_model is None:
            raise ImproveError("I cannot reach the language models to test them")
        installed = [m for m in self.list_models() if "embed" not in m["name"] and "moondream" not in m["name"] and "llava" not in m["name"]]
        names = [m["name"] for m in installed if not only or m["name"] in only]
        if not names:
            raise ImproveError("there are no chat models to test")
        results = bench.run_models(names, self.ask_model)
        size = {m["name"]: m.get("size_gb", 0) for m in installed}
        vram = self.vram_gb() if callable(self.vram_gb) else self.vram_gb
        picks = bench.recommend(results, vram_gb=vram, size_gb=size)
        payload = {"models": [{"model": r.model, "scores": r.scores, "seconds": r.seconds, "failed": r.failed} for r in results], "picks": picks}
        self.bench.add("models", payload)
        self._log("benchmark", kind="models", models=names)
        return payload

    # ---- proposing ---------------------------------------------------------------------------------------------------------------------
    def propose(self, days: int = 14) -> list[Proposal]:
        made = generate(self.proposals, self.report(days))
        runs = self.bench.history("models")
        if runs:
            current = {"ollama_model": getattr(self.settings, "ollama_model", ""), "vision_model": getattr(self.settings, "vision_model", "")}
            made += propose_models(self.proposals, runs[-1]["results"].get("picks", {}), current)
        understanding = self.bench.history("understanding")
        if understanding:
            last = understanding[-1]["results"]
            for sentence, expected, got in last.get("misses", [])[:5]:
                p = self.proposals.add(title=f"The benchmark sentence \"{sentence[:50]}\" is not handled", category="phrase", fingerprint=f"bench:{sentence}",
                                       summary=f"In the understanding benchmark, \"{sentence}\" should be {expected} but NEO gave {got}.",
                                       evidence=[f"expected {expected}, got {got}"],
                                       suggestion="Add or adjust a phrase pattern in the matching file under neo/brain/ (*_skills.py), then run the benchmark again. NEO cannot edit its own code.",
                                       risk="low" if expected != "none" else "high")
                if p:
                    made.append(p)
        self._log("proposals_made", count=len(made))
        return made

    # ---- deciding ----------------------------------------------------------------------------------------------------------------------
    def accept(self, key: str) -> str:
        p = self.proposals.get(key)
        if p is None:
            raise ImproveError(f"I don't have a proposal {key}")
        if p.status != "proposed":
            raise ImproveError(f"that proposal is already {p.status}")
        if not p.change:
            self.proposals.decide(p, "accepted")
            self._log("proposal_accepted", id=p.id, applied=False)
            return (f"Noted as accepted. This one is about code or behaviour, and I do not change my own code, so nothing was changed. "
                    f"The details and the suggested change are in data/proposals/{p.id}.md for you to apply.")
        try:
            entry = self.changes.apply(p.change, p.id)
        except ChangeError as exc:
            raise ImproveError(str(exc)) from exc
        if "ollama_model" in p.change and self.llm is not None:
            self.llm.model = p.change["ollama_model"]
        self.proposals.decide(p, "accepted")
        self._log("proposal_accepted", id=p.id, applied=True, change=p.change)
        return f"Done: {', '.join(f'{k} is now {v}' for k, v in p.change.items())}. A copy of the old settings was saved; say 'roll back the last change' to undo it."

    def reject(self, key: str) -> str:
        p = self.proposals.get(key)
        if p is None:
            raise ImproveError(f"I don't have a proposal {key}")
        if p.status != "proposed":
            raise ImproveError(f"that proposal is already {p.status}")
        self.proposals.decide(p, "rejected")
        self._log("proposal_rejected", id=p.id)
        return "Rejected. I won't suggest it again unless the evidence changes."

    def rollback(self) -> str:
        try:
            entry = self.changes.rollback()
        except ChangeError as exc:
            raise ImproveError(str(exc)) from exc
        if "ollama_model" in entry["before"] and self.llm is not None:
            self.llm.model = getattr(self.settings, "ollama_model", self.llm.model)
        proposal = self.proposals.get(entry.get("proposal", "")) if entry.get("proposal") else None
        if proposal is not None:
            self.proposals.decide(proposal, "rolled_back")
        self._log("change_rolled_back", id=entry["id"])
        return "Rolled back: " + ", ".join(f"{k} is back to {v if v != '<unset>' else 'the default'}" for k, v in entry["before"].items()) + "."
