"""Tools for looking at, searching, correcting and deleting what NEO remembers: your window into its memory."""

from datetime import datetime, timedelta

from neo.mem.manager import Memory
from neo.mem.store import KINDS
from neo.response import Response, list_names_for_speech
from neo.tools import Tool, ToolError

MAX_SHOWN = 40


def build_memory_tools(memory: Memory, now=datetime.now) -> list[Tool]:
    def memory_list(kind: str = "") -> Response:
        kind = (kind or "").strip().lower() or None
        if kind and kind not in KINDS:
            raise ToolError(f"I know these kinds of memory: {', '.join(KINDS)}")
        lines = memory.listing(kind)
        if not lines:
            return Response.of("I don't have any memories yet." if not kind else f"I don't have any {kind} memories.")
        shown = lines[:MAX_SHOWN] + ([f"... and {len(lines) - MAX_SHOWN} more"] if len(lines) > MAX_SHOWN else [])
        speech = f"I have {len(lines)} {'memories' if len(lines) != 1 else 'memory'}. They are on your screen."
        return Response("\n".join(shown), speech)

    def memory_about(name: str) -> Response:
        lines = memory.about(name)
        if not lines:
            return Response.of(f"I don't know anything about {name} yet.")
        return Response("\n".join(lines), " ".join(lines[:3]))

    def memory_search(query: str) -> Response:
        hits = memory.store.search(query, limit=6)
        if not hits:
            return Response.of("I don't remember anything like that.")
        return Response("\n".join(f"- [{h.item.kind}] {h.item.text}" for h in hits),
                        list_names_for_speech([h.item.text for h in hits[:3]]))

    def memory_delete(number) -> str:
        item = memory.item_number(int(number))
        if item is None:
            raise ToolError(f"there is no memory number {number}")
        memory.delete(item)
        return f"Deleted memory {number}: {item.text}"

    def memory_edit(number, text: str) -> str:
        item = memory.item_number(int(number))
        if item is None:
            raise ToolError(f"there is no memory number {number}")
        try:
            memory.edit(item, text)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        return f"Memory {number} now says: {text}"

    def memory_day(day: str = "yesterday") -> Response:
        today = now()
        offsets = {"today": 0, "yesterday": 1}
        if day.lower() in offsets:
            target = today - timedelta(days=offsets[day.lower()])
        else:
            names = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
            if day.lower() not in names:
                raise ToolError("tell me today, yesterday, or a day of the week")
            back = (today.weekday() - names.index(day.lower())) % 7 or 7
            target = today - timedelta(days=back)
        lines = memory.day_summary(target)
        if not lines:
            return Response.of(f"I have nothing recorded for {day}.")
        return Response("\n".join(lines), f"On {day} I recorded {len(lines)} things. The last was: {lines[-1].split(': ', 1)[-1]}.")

    def memory_procedure(query: str) -> Response:
        item = memory.procedure(query)
        if item is None:
            return Response.of("I don't have steps saved for that. Say, to do it, colon, and the steps, and I will remember.")
        return Response(item.text, item.text)

    def memory_project(action: str = "show", name: str = "") -> Response:
        if action == "set":
            if not name.strip():
                raise ToolError("which project?")
            memory.set_project(name)
            return Response.of(f"Okay. I'll file what you tell me under the project {name.strip()}.")
        if action == "show":
            if not memory.project:
                return Response.of("You haven't told me which project you're working on.")
            items = memory.project_memories()
            return Response("\n".join([f"Project: {memory.project}"] + [f"- {i.text}" for i in items]),
                            f"You're working on {memory.project}. I have {len(items)} memories filed under it.")
        raise ToolError("I can set the project or show it")

    def graph_stats() -> Response:
        graph = memory.graph
        if graph.locked:
            raise ToolError("the local knowledge graph is locked")
        return Response.of(f"The local knowledge graph has {len(graph.nodes)} nodes and {len(graph.edges)} connections.")

    def memory_stats() -> Response:
        stats = memory.store.stats()
        parts = ", ".join(f"{stats[k]} {k}" for k in KINDS if stats[k])
        text = f"I hold {stats['total']} memories: {parts or 'none yet'}."
        if stats["conflicts"]:
            text += f" {stats['conflicts']} contradiction waiting for your answer."
        return Response.of(text)

    return [
        Tool("memory_list", "List what NEO remembers, numbered.", {"kind": "optional: episodic, semantic, procedural, preference, project"}, "low", memory_list),
        Tool("memory_about", "Say what NEO knows about a person or project.", {"name": "the person or project"}, "low", memory_about),
        Tool("memory_search", "Search memories by meaning.", {"query": "what to look for"}, "low", memory_search),
        Tool("memory_delete", "Delete one memory by its number in the list.", {"number": "memory number"}, "medium", memory_delete),
        Tool("memory_edit", "Change the text of one memory by number.", {"number": "memory number", "text": "the new text"}, "medium", memory_edit),
        Tool("memory_day", "Say what happened on a day.", {"day": "today, yesterday or a weekday"}, "low", memory_day),
        Tool("memory_procedure", "Read back saved steps for doing something.", {"query": "the task"}, "low", memory_procedure),
        Tool("memory_project", "Set or show the project you are working on.", {"action": "set or show", "name": "project name"}, "low", memory_project),
        Tool("memory_stats", "Say how much NEO remembers.", {}, "low", memory_stats),
        Tool("graph_stats", "Count nodes and connections in the local knowledge graph.", {}, "low", graph_stats),
    ]
