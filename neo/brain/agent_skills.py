"""Voice commands for the agent team: give the whole team a goal, or one named specialist."""

import re

from neo.agents.team import NAMES
from neo.brain import Action, Decision, Reply
from neo.brain.text import clean_sentence
from neo.tools import Tool

I = re.IGNORECASE
TEAM_GOAL = re.compile(r"^(?:have|ask|get|let|tell) (?:the )?(?:whole )?(?:team|agents|specialists)(?: to)? (?P<g>.{4,300})$|^team[:,] (?P<g2>.{4,300})$", I)
AGENT_GOAL = re.compile(r"^(?:have|ask|get|let|tell) (?:the )?(?P<a>[a-z][a-z ]{2,20}?) agent(?: to| about| for)? (?P<g>.{3,300})$", I)
LIST_TEAM = re.compile(r"^(?:who(?:'s| is| are) (?:on )?(?:the )?team|list (?:the )?(?:agents|specialists|team)|what agents do you have|which agents do you have|show (?:me )?(?:the )?agents)$", I)
SCOPE = re.compile(r"^what can (?:the )?(?P<a>[a-z][a-z ]{2,20}?) agent do$|^what is (?:the )?(?P<a2>[a-z][a-z ]{2,20}?) agent allowed to do$", I)


def agent_name(words: str) -> str | None:
    key = re.sub(r"\s+", "_", words.strip().lower())
    aliases = {"data": "data_science", "data_scientist": "data_science", "pm": "project_manager", "project": "project_manager", "assistant": "personal_assistant",
               "personal": "personal_assistant", "researcher": "research", "coder": "coding", "code": "coding", "quality": "qa", "browsing": "browser", "web": "browser"}
    key = aliases.get(key, key)
    return key if key in NAMES else None


class AgentSkills:
    def match(self, text: str, tools: list[Tool] | None = None) -> Decision | None:
        s = clean_sentence(text)
        if not s:
            return None
        if LIST_TEAM.match(s):
            return Action("team_list")
        found = SCOPE.match(s)
        if found:
            name = agent_name(found.group("a") or found.group("a2"))
            return Action("team_scope", {"agent": name.replace("_", " ")}) if name else Reply("I don't have an agent with that name. Say 'list the agents'.")
        found = TEAM_GOAL.match(s)
        if found:
            return Action("team_run", {"goal": (found.group("g") or found.group("g2")).strip()})
        found = AGENT_GOAL.match(s)
        if found:
            name = agent_name(found.group("a"))
            if name:
                return Action("team_run", {"goal": found.group("g").strip(), "agents": name})
        return None

    def decide(self, text: str, tools: list[Tool], history=None) -> Decision:
        return self.match(text, tools) or Reply("I don't understand that yet.")
