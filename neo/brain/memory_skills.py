"""Voice commands for memory: review, correct, delete, ask about a person, ask about a day, steps, projects.

Plain patterns, like the other skills. Deleting and editing are medium risk, so NEO always asks first.
"""

import re

from neo.brain import Action, Decision, Reply
from neo.brain.text import clean_sentence, tidy
from neo.spoken import words_to_digits
from neo.tools import Tool

I = re.IGNORECASE
LIST_MEMORIES = re.compile(r"^(?:list|show|read|display|open|what are|tell me)(?: me)?(?: out)?(?: all)?(?: of)? (?:my |the |your )?(?:(?P<kind>episodic|semantic|procedural|preference|project) )?(?:memories|memory list|memory)$", I)
HOW_MUCH = re.compile(r"^how (?:much|many things) (?:do you )?(?:remember|know about me)$|^how many memories (?:do you have|are there)$|^(?:memory|memories) (?:status|stats|summary)$", I)
DELETE = re.compile(r"^(?:forget|delete|remove|erase) (?:memory|memories|the memory)(?: number| no\.?| #)? ?(?P<n>\d+)$", I)
EDIT = re.compile(r"^(?:edit|change|update|correct) (?:memory|the memory)(?: number| no\.?| #)? ?(?P<n>\d+) (?:to|so it says|saying)[: ]+(?P<text>.+)$", I)
WHO_IS = re.compile(r"^(?:who is|who's|what do you know about|tell me about)\s+(?P<name>[a-z][a-z' -]{1,30})$", I)
DAY = re.compile(r"^(?:what did i do|what have i done|what happened|what did we do|what was i doing)(?: on)?(?: (?P<day>today|yesterday|monday|tuesday|wednesday|thursday|friday|saturday|sunday))?$", I)
STEPS = re.compile(r"^how (?:do|did|should|can) i (?P<task>.{4,60})$", I)
PROJECT_SET = re.compile(r"^(?:i'?m|i am) (?:working on|on) (?:the )?(?:project )?(?P<name>[a-z0-9][\w' -]{1,40})$|^(?:switch|change) (?:to )?(?:the )?project (?P<name2>[\w' -]{1,40})$|^(?:set|start) (?:the )?project (?:to |as )?(?P<name3>[\w' -]{1,40})$", I)
PROJECT_SHOW = re.compile(r"^(?:what|which) project (?:am i (?:on|working on)|is this)$|^(?:my )?current project$", I)
CORRECTING = re.compile(r"^(?:actually|correction|update|no wait|wait)[, :]+(?P<text>my .+ (?:is|are) .+|i (?:live|work|stay) .+)$", I)
PREFER = re.compile(r"^(?P<text>i (?:always |usually |really )?prefer .{3,80})$", I)
PROCEDURE_SAVE = re.compile(r"^(?:remember|save|note)(?: that)?(?: how)? (?P<text>to .{3,60}[:,].{5,})$", I)


class MemorySkills:
    def __init__(self, memory=None):
        self.memory = memory

    def decide(self, text: str, tools: list[Tool], history=None) -> Decision:
        return self.match(text, tools) or Reply("I don't understand that yet.")

    def match(self, text: str, tools: list[Tool] | None = None) -> Decision | None:
        s = clean_sentence(text)
        if not s:
            return None
        if (found := LIST_MEMORIES.match(s)):
            return Action("memory_list", {"kind": (found.group("kind") or "").lower()})
        if HOW_MUCH.match(s):
            return Action("memory_stats")
        if re.fullmatch(r"(?:how is (?:your|my|the) knowledge graph(?: looking)?|(?:show )?(?:your |my )?knowledge graph status)", s, I):
            return Action("graph_stats")
        if (found := DELETE.match(s)):
            return Action("memory_delete", {"number": int(found.group("n"))})
        if (found := EDIT.match(words_to_digits(s))):
            return Action("memory_edit", {"number": int(found.group("n")), "text": found.group("text").strip()})
        if (found := CORRECTING.match(tidy(text))):       # "actually" is dropped by clean_sentence, so look at the raw wording
            return Action("remember", {"fact": "actually " + found.group("text").strip()})
        if (found := PROCEDURE_SAVE.match(s)):
            return Action("remember", {"fact": found.group("text").strip()})
        if (found := PREFER.match(s)):
            return Action("remember", {"fact": found.group("text").strip()})
        if PROJECT_SHOW.match(s):
            return Action("memory_project", {"action": "show"})
        if (found := PROJECT_SET.match(s)):
            name = found.group("name") or found.group("name2") or found.group("name3")
            return Action("memory_project", {"action": "set", "name": name.strip()})
        if (found := DAY.match(s)):
            return Action("memory_day", {"day": (found.group("day") or "today").lower()})
        if (found := WHO_IS.match(s)) and self.memory is not None:
            name = found.group("name").strip()
            if name.lower().startswith(("my ", "your ", "the ", "this ", "that ", "it ", "he ", "she ")):
                return None                    # "who is my manager" is a question about YOU: the facts skill answers it
            if self.memory.graph.find(name) is not None or self.memory.about(name):
                return Action("memory_about", {"name": name})
        if (found := STEPS.match(s)) and self.memory is not None and self.memory.procedure(found.group("task"), touch=False) is not None:
            return Action("memory_procedure", {"query": found.group("task")})
        return None
