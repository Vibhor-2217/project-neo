"""Tools: the actions NEO is able to perform.

A tool is a plain Python function plus a description. The brain sees the
description and chooses which tool to call. Adding a new capability means
adding one Tool to the registry, nothing else.
"""

from dataclasses import dataclass
from typing import Callable


class ToolError(Exception):
    """Raised by a tool when it cannot do what was asked (missing folder, etc.)."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, str]  # argument name -> short type/meaning
    risk: str                   # "low" runs automatically, "medium" needs confirmation
    func: Callable[..., str]
    # What a "path" argument refers to: "dir" (folders only), "file", or "any".
    # With "any", the orchestrator switches to the matching file or folder tool.
    path_kind: str = "dir"
    # Optional: the question to ask before running, built from the arguments ("Move report.docx to Downloads?").
    ask: Callable[[dict], str] | None = None
    # Optional: how to check the result on the machine (see neo/outcome.py). Called with the arguments just before the tool runs;
    # returns a probe that is called right after and says whether the result is really there.
    verify: Callable[[dict], Callable] | None = None


class ToolRegistry:
    def __init__(self):
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def all(self) -> list[Tool]:
        return list(self._tools.values())
