"""Hybrid brain: instant skills and rules first, the LLM only for what's left.

Order for every sentence:
    1. skills  - small talk, time, maths, timers, notes, volume, web (instant)
    2. rules   - files, folders and apps (instant)
    3. a bare file or folder name, such as "project neo"
    4. the LLM - open-ended chat and unusual phrasings (about 3 s)

Why: the rules are instant, predictable, and can't invent actions. The LLM is slow
on a 4 GB GPU and sometimes guesses (it once turned a question into an app launch).
"""

from pathlib import Path

from neo.brain import Action, Decision, Reply
from neo.brain.rules import RuleBrain, clean_sentence
from neo.paths import match_priority, resolve_name
from neo.tools import Tool

# The only tools the LLM may call: the file tools, and (owner's yes, 28 Nov 2026) a fixed set of low-risk everyday tools. The model
# is shown only the ones that fit the sentence (neo/tools/utcp.py). Anything medium or high risk, and anything that deletes, is
# reached by rules only, so a 3B model can never lock the screen, cancel timers or touch files by accident.
FILE_TOOLS = {"list_folder", "open_folder", "open_file", "read_file", "find_files"}
EVERYDAY_TOOLS = {"set_volume", "battery", "screenshot", "media_control", "set_timer", "list_timers", "add_note", "read_notes",
                  "window_action", "list_windows", "active_window", "play_video", "write_document"}
LLM_TOOLS = FILE_TOOLS | EVERYDAY_TOOLS
FREE_TEXT_ARGS = ("text", "label")          # words the model writes into a note or a timer: they must be the user's own
FREE_TEXT_BY_TOOL = {"play_video": ("query",), "write_document": ("topic",)}     # what to play or write about: the user's words too
_INSTRUCTION_WORDS = {"make", "new", "note", "notes", "create", "created", "take", "write", "down", "jot", "add", "added", "remind",
                      "reminder", "timer", "set", "save", "saved", "please", "can", "you", "the", "and", "for", "that", "this", "about"}


def _free_text_is_yours(decision: Action, said: str) -> bool:
    """The words the model put into a note or timer label must be the user's own content words ("make a new note" must not become
    "New note created", and "create a note" must not become a note the model invented)."""
    import re
    spoken = set(re.findall(r"[a-z0-9']+", said.lower())) - _INSTRUCTION_WORDS
    for key in FREE_TEXT_ARGS + FREE_TEXT_BY_TOOL.get(decision.tool, ()):
        value = str(decision.args.get(key, "") or "")
        if not value.strip():
            continue
        words = [w for w in re.findall(r"[a-z0-9']+", value.lower()) if len(w) > 2 and w not in _INSTRUCTION_WORDS]
        if not words or sum(w in spoken for w in words) / len(words) < 0.6:
            return False
    return True


class HybridBrain:
    def __init__(self, rules: RuleBrain, llm, roots: list[Path] | None = None, skills=None,
                 aliases: list[str] | None = None):
        self.rules = rules
        self.llm = llm
        self.roots = roots or []
        # one skill matcher or a list of them, tried in order
        self.skills = list(skills) if isinstance(skills, (list, tuple)) else ([skills] if skills else [])
        self.aliases = {a.lower() for a in (aliases or [])}

    def decide(self, text: str, tools: list[Tool], history: list[dict] | None = None) -> Decision:
        for matcher in (*self.skills, self.rules):
            decision = matcher.match(text, tools)
            if decision is not None:
                return decision

        # Only a name, such as "project neo", that exactly matches a real item is opened.
        phrase = clean_sentence(text)
        if phrase.lower() in self.aliases:                    # just "desktop" or "documents"
            return Action(tool="open_folder", args={"path": phrase})
        if self.roots and 0 < len(phrase.split()) <= 4 and self._exact_item(phrase):
            return Action(tool="open_folder", args={"path": phrase})

        near = self._near_item(phrase) if self.roots and 0 < len(phrase.split()) <= 4 else None
        if near:                                              # "project neon" / "project nu" said for the folder "PROJECT NEO"
            return Action(tool="open_folder", args={"path": near})

        if self.llm is None:  # rules-only mode: no model, no waiting
            return Reply("I don't understand that yet. Say help to see what I can do.")

        # BrainError from the LLM propagates to the orchestrator, which falls back to rules.
        decision = self.llm.decide(text, [t for t in tools if t.name in LLM_TOOLS and t.risk == "low"], history)
        if isinstance(decision, Action) and decision.tool not in LLM_TOOLS:
            return Reply("I can't do that yet.")
        if isinstance(decision, Action) and not _free_text_is_yours(decision, text):
            return Reply("I can't do that yet.")       # a note or a timer label the model made up is never saved
        return decision

    def _near_item(self, phrase: str) -> str | None:
        """The one folder or file directly under an allowed root that sounds like `phrase` (a misheard name), or None.
        Only a bare name, several letters long, and only when exactly one item is that close, so nothing is guessed."""
        import difflib
        import re

        def plain(text: str) -> str:
            return re.sub(r"[^a-z0-9]", "", text.lower().rsplit(".", 1)[0] if "." in text[-6:] else text.lower())

        wanted = plain(phrase)
        if len(wanted) < 6:
            return None
        found: set[str] = set()
        for root in self.roots:
            try:
                names = [p.name for p in Path(root).iterdir()]
            except OSError:
                continue
            for name in names:
                candidate = plain(name)
                if candidate and candidate != wanted and difflib.SequenceMatcher(None, wanted, candidate).ratio() >= 0.86:
                    found.add(name)
        return found.pop() if len(found) == 1 else None

    def _exact_item(self, phrase: str) -> bool:
        matches = resolve_name(phrase, [], self.roots, kind="any", max_depth=1)
        return any(match_priority(phrase, path.name) == 0 for path in matches)
