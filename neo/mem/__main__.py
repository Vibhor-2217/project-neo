"""Review what NEO remembers, from a terminal:  python -m neo.mem list | search WORDS | edit N TEXT | delete N | stats | people

Everything here goes through the same Memory code as the voice commands, so deletions and edits are written to the audit log.
"""

import argparse
import sys

from neo.audit import AuditLog
from neo.config import Settings
from neo.mem.embed import HashingEmbedder
from neo.mem.graph import KnowledgeGraph
from neo.mem.manager import Memory
from neo.mem.store import KINDS, MemoryStore


def build(settings: Settings, embedder=None) -> Memory:
    return Memory(MemoryStore(settings.data_dir / "memory2.json", embedder or HashingEmbedder(), audit=AuditLog(settings.audit_log)),
                  KnowledgeGraph(settings.data_dir / "graph.json"))


def run(argv: list[str], settings: Settings, out=print, ask=input, embedder=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m neo.mem", description="Review NEO's memory")
    sub = parser.add_subparsers(dest="command", required=True)
    lister = sub.add_parser("list", help="show every memory, numbered")
    lister.add_argument("kind", nargs="?", choices=KINDS)
    sub.add_parser("search").add_argument("words", nargs="+")
    edit = sub.add_parser("edit")
    edit.add_argument("number", type=int)
    edit.add_argument("text", nargs="+")
    sub.add_parser("delete").add_argument("number", type=int)
    sub.add_parser("stats")
    sub.add_parser("people")
    args = parser.parse_args(argv)
    memory = build(settings, embedder)

    if args.command == "list":
        lines = memory.listing(args.kind)
        out("\n".join(lines) if lines else "No memories yet.")
    elif args.command == "search":
        hits = memory.store.search(" ".join(args.words), limit=10, touch=False)
        out("\n".join(f"[{h.item.kind}] {h.item.text}" for h in hits) if hits else "Nothing like that.")
    elif args.command == "edit":
        item = memory.item_number(args.number)
        if item is None:
            out(f"There is no memory number {args.number}.")
            return 1
        memory.edit(item, " ".join(args.text))
        out(f"Memory {args.number} now says: {' '.join(args.text)}")
    elif args.command == "delete":
        item = memory.item_number(args.number)
        if item is None:
            out(f"There is no memory number {args.number}.")
            return 1
        if ask(f"Delete memory {args.number} ('{item.text}')? This cannot be undone. [y/N] ").strip().lower() not in ("y", "yes"):
            out("Nothing deleted.")
            return 0
        memory.delete(item)
        out(f"Deleted memory {args.number}.")
    elif args.command == "stats":
        out(str(memory.store.stats()))
    elif args.command == "people":
        out("\n".join(f"{name}: " + " ".join(memory.graph.describe(name)) for name in memory.graph.people()) or "No people yet.")
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:], Settings.load()))
