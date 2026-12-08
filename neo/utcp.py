"""NEO as a UTCP tool provider: the manual, and calling one tool through NEO's own safety.

    python -m neo.utcp manual [--out docs/utcp/neo_manual.json]     write NEO's UTCP manual (all tools, with risk tags)
    python -m neo.utcp call <tool> '<json args>'                      run one tool, exactly as if the owner had asked by voice

A call goes through the orchestrator: allowed folders, the names-must-be-in-the-request check, dry run, the outcome checks and
the audit log all apply, and medium or high risk tools ask the owner at this terminal before anything happens. A tool that is not
in the manual is refused. Reads: the tool registry and whatever the tool reads. Writes: the manual file, the audit log, and
whatever the tool writes.
"""

import argparse
import json
import sys
from pathlib import Path

from neo.brain import Action
from neo.config import PROJECT_ROOT, Settings
from neo.tools.utcp import manual

DEFAULT_OUT = PROJECT_ROOT / "docs" / "utcp" / "neo_manual.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m neo.utcp", description="NEO's UTCP manual and tool calls")
    sub = parser.add_subparsers(dest="command", required=True)
    out = sub.add_parser("manual", help="write NEO's UTCP manual")
    out.add_argument("--out", type=Path, default=DEFAULT_OUT)
    call = sub.add_parser("call", help="run one tool through NEO's safety checks")
    call.add_argument("tool")
    call.add_argument("args", nargs="?", default="{}")
    options = parser.parse_args(argv)

    from neo.cli import build_app, keyboard_confirm, keyboard_confirm_strict

    app = build_app(Settings.load(), "rules", confirm=keyboard_confirm)
    orchestrator = app.orchestrator
    if options.command == "manual":
        options.out.parent.mkdir(parents=True, exist_ok=True)
        options.out.write_text(json.dumps(manual(orchestrator.tools.all()), indent=1), encoding="utf-8")
        print(f"Wrote {len(orchestrator.tools.all())} tools to {options.out}")
        return 0

    try:
        args = json.loads(options.args or "{}")
    except ValueError as exc:
        print(f"Error: args must be a JSON object ({exc})")
        return 2
    if not isinstance(args, dict):
        print("Error: args must be a JSON object")
        return 2
    if orchestrator.tools.get(options.tool) is None:
        print(f"Error: NEO has no tool called '{options.tool}'")
        return 2
    orchestrator.confirm_strict = keyboard_confirm_strict
    orchestrator.audit.record("utcp_call", tool=options.tool, args=args)
    request = " ".join(str(value) for value in args.values())       # the names in the call count as what was asked for
    response = orchestrator._run(Action(options.tool, args), request)
    print(response.display)
    return 1 if response.display.startswith("Error") else 0


if __name__ == "__main__":
    sys.exit(main())
