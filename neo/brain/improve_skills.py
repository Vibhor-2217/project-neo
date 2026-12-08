"""Voice commands for self-improvement. Specific phrases only."""

import re

from neo.brain import Action, Decision, Reply
from neo.brain.text import clean_sentence
from neo.tools import Tool

I = re.IGNORECASE
REPORT = re.compile(r"^(?:show|give me|read me) (?:me )?(?:your |a |the )?(?:performance|self) (?:report|review)(?: for the (?:last|past) (?P<d>\d+) days)?$|^how (?:well )?have you been (?:performing|doing at your job)$|^what (?:went wrong|have you been getting wrong)(?: lately| recently)?$", I)
PROPOSE = re.compile(r"^(?:suggest|propose|write|make) (?:some |any )?(?:improvements|proposals|upgrades)(?: for yourself)?$|^what could you (?:improve|do better)$|^how could you (?:improve|do better|get better)$|^how can you (?:improve|get better)$", I)
LIST = re.compile(r"^(?:list|show) (?:your |the |my )?(?:improvement )?proposals$|^what proposals do you have$", I)
SHOW = re.compile(r"^(?:show|read|open|explain) (?:me )?(?:improvement )?proposal (?:number )?(?P<n>\w+)$", I)
BENCH = re.compile(r"^(?:run|do|start) (?:your |the |a )?(?:understanding )?benchmark$|^(?:benchmark|test) (?:your )?understanding$|^how well do you understand(?: me)?$", I)
BENCH_MODELS = re.compile(r"^(?:benchmark|compare|test) (?:the |your |all )?(?:language )?models$|^which (?:language )?model is (?:best|better)$", I)
ACCEPT = re.compile(r"^accept (?:improvement )?proposal (?:number )?(?P<n>\w+)$", I)
REJECT = re.compile(r"^(?:reject|decline|dismiss) (?:improvement )?proposal (?:number )?(?P<n>\w+)$", I)
ROLLBACK = re.compile(r"^(?:roll ?back|undo|revert) (?:the |your )?(?:last )?(?:self[- ])?(?:change|improvement|update)s?$", I)
CHANGES = re.compile(r"^what (?:changes )?(?:have you|did you) (?:made|change)(?: to yourself)?$|^(?:list|show) (?:your |the )?(?:self[- ])?changes$", I)


class ImproveSkills:
    def match(self, text: str, tools: list[Tool] | None = None) -> Decision | None:
        s = clean_sentence(text)
        if not s:
            return None
        found = REPORT.match(s)
        if found:
            return Action("improve_report", {"days": int(found.groupdict().get("d") or 14)})
        if PROPOSE.match(s):
            return Action("improve_propose")
        if LIST.match(s):
            return Action("improve_list")
        found = SHOW.match(s)
        if found:
            return Action("improve_show", {"number": found.group("n")})
        if BENCH_MODELS.match(s):
            return Action("improve_benchmark_models")
        if BENCH.match(s):
            return Action("improve_benchmark")
        found = ACCEPT.match(s)
        if found:
            return Action("improve_accept", {"number": found.group("n")})
        found = REJECT.match(s)
        if found:
            return Action("improve_reject", {"number": found.group("n")})
        if ROLLBACK.match(s):
            return Action("improve_rollback")
        if CHANGES.match(s):
            return Action("improve_changes")
        return None

    def decide(self, text: str, tools: list[Tool], history=None) -> Decision:
        return self.match(text, tools) or Reply("I don't understand that yet.")
