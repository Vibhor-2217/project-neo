"""NEO's tool catalogue as a UTCP manual, and picking the few tools a sentence needs.

UTCP (Universal Tool Calling Protocol, https://www.utcp.io) describes tools in a "manual": name, description, an input schema and
how to call each one. NEO's manual lists every tool with its risk level as a tag, and a `cli` call template that runs the tool
through `python -m neo.utcp call`, which goes through NEO's normal safety checks, questions and audit log. An outside agent
reading the manual therefore gets exactly the power the owner has by voice, never more.

The same manual is what the local model is shown, but only a few entries at a time when the list is long (the idea behind "code
execution with MCP": load the tools you need, not all of them). The running NEO gives the model only five file tools
(neo/brain/hybrid.py, LLM_TOOLS), which fit as they are and are never filtered. A long list (all 209 tools are about 3,700 tokens,
while the model reads 2,048) would be cut by Ollama and lose NEO's own rules; `pick` keeps any list inside a fixed budget.

Reads: the tool registry. Writes: nothing (the `manual` command of neo/utcp.py writes docs/utcp/neo_manual.json).
"""

import math
import re
from collections import Counter

from neo.tools import Tool

UTCP_VERSION = "1.0.1"
MANUAL_VERSION = "1.0.0"
PROMPT_BUDGET_CHARS = 2800          # about 700 tokens of tool lines; with the rules, history and reply this fits num_ctx 2048
MAX_TOOLS = 10

_STOP = {"a", "an", "the", "my", "me", "i", "you", "your", "to", "of", "in", "on", "for", "and", "or", "is", "it", "that", "this",
         "please", "can", "could", "would", "what", "which", "with", "from", "at", "be", "do", "does", "did", "are", "was", "there",
         "some", "any", "all", "so", "now", "just", "want", "like", "how", "about", "up", "out", "tell", "say", "neo"}
# A few everyday words for what a tool's description calls something else.
_SYNONYMS = {"sound": "volume", "loud": "volume", "louder": "volume", "quieter": "volume", "music": "media", "song": "media",
             "track": "media", "picture": "image", "photo": "image", "pic": "image", "remind": "reminder", "alarm": "timer",
             "directory": "folder", "doc": "document", "pdf": "file", "txt": "file", "internet": "network", "wifi": "network",
             "todo": "task", "mail": "email", "inbox": "email", "website": "site", "web": "site", "google": "search"}
# Everyday words for the tools people use most, kept as UTCP tags ("keyword:...") so the picker and outside agents see the same.
KEYWORDS = {
    "set_volume": "volume sound speaker speakers loud louder quiet quieter softer crank turn mute unmute",
    "media_control": "music song songs track skip next previous pause play resume",
    "screenshot": "screenshot screen capture grab snapshot image whole",
    "battery": "battery charge juice power plugged laptop left",
    "network_status": "internet wifi connected online offline network",
    "add_note": "note jot write remember down",
    "read_notes": "notes read back",
    "set_timer": "timer alarm remind reminder ping minutes seconds hours later",
    "list_timers": "timers running left",
    "list_processes": "programs apps processes hogging slow memory processor cpu",
    "window_action": "window minimise minimize maximise maximize restore snap half left right shrink taskbar",
    "list_windows": "windows open apps list",
    "lock_screen": "lock computer screen",
    "web_search": "search look google weather web",
    "task_list": "todo tasks list",
    "task_add": "todo task add",
}


def _words(text: str) -> list[str]:
    out = []
    text = re.sub(r"\bto[- ]do\b", "todo", text.lower())
    for word in re.findall(r"[a-z0-9]+", text.replace("_", " ")):
        if word in _STOP or len(word) < 2:
            continue
        word = _SYNONYMS.get(word, word)
        for suffix in ("ing", "es", "ed", "s"):          # "folders" ~ "folder", "opening" ~ "open"
            if len(word) > len(suffix) + 2 and word.endswith(suffix):
                word = word[: -len(suffix)]
                break
        if len(word) > 3 and word.endswith("e"):         # "use" ~ "using" -> "us", "make" ~ "making"
            word = word[:-1]
        out.append(word)
    return out


def tool_entry(tool: Tool) -> dict:
    """One tool in UTCP manual form."""
    return {
        "name": tool.name,
        "description": tool.description,
        "inputs": {"type": "object", "properties": {name: {"type": "string", "description": meaning} for name, meaning in tool.parameters.items()},
                   "required": []},
        "outputs": {"type": "object", "properties": {"display": {"type": "string"}, "speech": {"type": "string"}}},
        "tags": [f"risk:{tool.risk}"] + (["verified:yes"] if tool.verify is not None else [])
                + [f"keyword:{word}" for word in KEYWORDS.get(tool.name, "").split()],
        "tool_call_template": {
            "call_template_type": "cli",
            "commands": [{"command": f"python -m neo.utcp call {tool.name} UTCP_ARG_args_UTCP_END", "append_to_final_output": True}],
        },
    }


def manual(tools: list[Tool]) -> dict:
    return {
        "utcp_version": UTCP_VERSION,
        "manual_version": MANUAL_VERSION,
        "info": {"title": "NEO", "version": MANUAL_VERSION,
                 "description": "Tools of NEO, a local Windows assistant. Every call goes through NEO's safety checks; medium and high "
                                "risk tools ask the owner first. 'args' is a JSON object of the inputs."},
        "tools": [tool_entry(tool) for tool in tools],
    }


def prompt_line(tool: Tool) -> str:
    params = ", ".join(tool.parameters) or "none"
    return f"- {tool.name}({params}): {tool.description}"


class ToolPicker:
    """Scores tools against a sentence (word overlap, rarer words count more) and returns the best few within a budget."""

    def __init__(self, tools: list[Tool]):
        self.tools = list(tools)
        self._bags = [Counter(_words(f"{t.name} {t.name} {t.description} {' '.join(t.parameters)} {KEYWORDS.get(t.name, '')} {KEYWORDS.get(t.name, '')}"))
                      for t in self.tools]
        seen = Counter(word for bag in self._bags for word in bag)
        self._idf = {word: math.log(1 + len(self.tools) / count) for word, count in seen.items()}

    def pick(self, text: str, budget: int = PROMPT_BUDGET_CHARS, limit: int = MAX_TOOLS) -> list[Tool]:
        if len(self.tools) <= limit and sum(len(prompt_line(t)) + 1 for t in self.tools) <= budget:
            return list(self.tools)          # a short list fits as it is: nothing is hidden from the model
        wanted = set(_words(text))
        if not wanted:
            return []
        scored = []
        for index, (tool, bag) in enumerate(zip(self.tools, self._bags)):
            score = sum(self._idf.get(word, 0.0) * (1 + 0.2 * min(bag[word], 3)) for word in wanted if word in bag)
            if score > 0:
                scored.append((score, index, tool))
        chosen, used = [], 0
        for _, _, tool in sorted(scored, key=lambda item: (-item[0], item[1])):
            cost = len(prompt_line(tool)) + 1
            if len(chosen) >= limit or used + cost > budget:
                continue
            chosen.append(tool)
            used += cost
        return chosen


_pickers: dict[tuple, ToolPicker] = {}


def pick_tools(text: str, tools: list[Tool], budget: int = PROMPT_BUDGET_CHARS, limit: int = MAX_TOOLS) -> list[Tool]:
    """The tools worth showing the model for this sentence (the picker is built once per set of tools)."""
    key = tuple(t.name for t in tools)
    picker = _pickers.get(key)
    if picker is None:
        picker = _pickers[key] = ToolPicker(tools)
    return picker.pick(text, budget, limit)
