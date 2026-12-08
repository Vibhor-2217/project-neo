"""Tools for self-improvement. NEO writes proposals; it changes only its own model preference, only after a yes, and it can roll that back."""

from neo.improve.engine import Improver, ImproveError
from neo.response import Response
from neo.tools import Tool, ToolError


def build_improve_tools(improver: Improver) -> list[Tool]:
    def guard(function, *args):
        try:
            return function(*args)
        except ImproveError as exc:
            raise ToolError(str(exc)) from exc

    def improve_report(days: int = 14) -> Response:
        a = improver.report(int(days))
        lines = a.summary_lines()
        return Response("\n".join(lines), lines[0] + (f" I did not understand {sum(a.not_understood.values())} sentences." if a.not_understood else " Nothing stands out."))

    def improve_propose() -> Response:
        made = improver.propose()
        open_ones = improver.proposals.all("proposed")
        if not open_ones:
            return Response.of("I have no proposals right now. Either things are going fine, or I need more history (and a benchmark run).")
        lines = [f"{n}. [{p.category}] {p.title}" for n, p in enumerate(improver.proposals.numbered(), 1) if p.status == "proposed"]
        return Response("\n".join(lines) + "\n(These are suggestions. I don't change my own code.)", f"I wrote {len(made)} new proposals; {len(open_ones)} are open. The first is {open_ones[0].title}.")

    def improve_list() -> Response:
        items = improver.proposals.numbered()
        if not items:
            return Response.of("I have no proposals yet. Say 'suggest improvements'.")
        return Response("\n".join(f"{n}. [{p.status}] {p.title}" for n, p in enumerate(items, 1)), f"I have {len(items)} proposals, {len(improver.proposals.all('proposed'))} still open.")

    def improve_show(number: str) -> Response:
        p = improver.proposals.get(str(number))
        if p is None:
            raise ToolError(f"I don't have a proposal {number}")
        from neo.improve.proposals import render
        return Response(render(p), f"{p.title}. {p.summary}")

    def improve_benchmark() -> Response:
        result, notes = improver.benchmark_understanding()
        lines = [f"Understanding benchmark: {result.correct} of {result.total} right ({result.accuracy:.0%}); routing takes {result.median_ms:.1f} ms (95th percentile {result.p95_ms:.1f} ms).",
                 f"Conversation turned into a command: {len(result.false_commands)} (this must stay 0)."]
        lines += [f"  missed: \"{s}\" expected {e}, got {g}" for s, e, g in result.misses[:10]]
        lines += [f"  since last time: {n}" for n in notes]
        return Response("\n".join(lines), lines[0] + (" " + notes[0] if notes else ""))

    def improve_benchmark_models() -> Response:
        payload = guard(improver.benchmark_models)
        lines = ["Model benchmark (same questions for every model):"]
        for m in payload["models"]:
            lines.append(f"  {m['model']}: " + (f"failed ({m['failed']})" if m["failed"] else ", ".join(f"{t} {s:.0%} in {m['seconds'][t]:.1f}s" for t, s in m["scores"].items())))
        for task, pick in payload["picks"].items():
            lines.append(f"  best for {task}: {pick['model']} ({pick['score']:.0%})")
        return Response("\n".join(lines), lines[1].strip() if len(lines) > 1 else "I could not test any model.")

    def improve_accept(number: str) -> Response:
        return Response.of(guard(improver.accept, str(number)))

    def improve_reject(number: str) -> Response:
        return Response.of(guard(improver.reject, str(number)))

    def improve_rollback() -> Response:
        return Response.of(guard(improver.rollback))

    def improve_changes() -> Response:
        entries = improver.changes.entries()
        if not entries:
            return Response.of("I have not changed anything about myself.")
        lines = [f"{e['id']}. " + ", ".join(f"{k}: {e['before'][k]} -> {v}" for k, v in e["after"].items()) + (" (rolled back)" if e.get("rolled_back") else "") for e in entries[-10:]]
        return Response("\n".join(lines), f"I have made {len(entries)} change{'s' if len(entries) != 1 else ''} to my own preferences, all with your approval.")

    return [
        Tool("improve_report", "Say how NEO has been doing from its record.", {"days": "how many days"}, "low", improve_report),
        Tool("improve_propose", "Write improvement proposals from the record and benchmarks.", {}, "low", improve_propose),
        Tool("improve_list", "List improvement proposals.", {}, "low", improve_list),
        Tool("improve_show", "Show one proposal.", {"number": "its number"}, "low", improve_show),
        Tool("improve_benchmark", "Run the understanding benchmark.", {}, "low", improve_benchmark),
        Tool("improve_benchmark_models", "Benchmark the installed language models (uses the graphics card for a minute or two).", {}, "medium", improve_benchmark_models,
             ask=lambda a: "Benchmark the installed language models? It uses your graphics card for a minute or two."),
        Tool("improve_accept", "Accept a proposal. Only a model preference is ever applied; code is never changed.", {"number": "its number"}, "medium", improve_accept,
             ask=lambda a: f"Accept proposal {a.get('number')}? If it changes a model preference I will save the old settings first."),
        Tool("improve_reject", "Reject a proposal.", {"number": "its number"}, "low", improve_reject),
        Tool("improve_rollback", "Undo the last change NEO made to its own preferences.", {}, "medium", improve_rollback,
             ask=lambda a: "Roll back the last change I made to my own preferences?"),
        Tool("improve_changes", "List the changes NEO made to its own preferences.", {}, "low", improve_changes),
    ]
