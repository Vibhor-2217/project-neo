"""Tools for the agent team. Running the team is low risk because nothing an agent runs can change anything or ask for approval."""

from neo.agents.coordinator import Coordinator
from neo.agents.team import TEAM
from neo.response import Response
from neo.tools import Tool, ToolError


def build_agent_tools(coordinator: Coordinator, tools) -> list[Tool]:
    def team_run(goal: str, agents: str = "") -> Response:
        if not goal.strip():
            raise ToolError("what should the team work on?")
        names = [a.strip().lower().replace(" ", "_") for a in agents.split(",") if a.strip()]
        unknown = [n for n in names if n not in TEAM]
        if unknown:
            raise ToolError(f"I don't have an agent called {unknown[0].replace('_', ' ')}")
        report = coordinator.run(goal, names or None)
        return Response(report.display, report.spoken)

    def team_list() -> Response:
        lines = [f"{spec.name.replace('_', ' ')}: {spec.role}" for spec in TEAM.values()]
        return Response("\n".join(lines), f"I have {len(lines)} specialist agents: " + ", ".join(n.replace("_", " ") for n in TEAM) + ".")

    def team_scope(agent: str) -> Response:
        name = agent.strip().lower().replace(" ", "_")
        spec = TEAM.get(name)
        if spec is None:
            raise ToolError(f"I don't have an agent called {agent}")
        available = sorted(t for t in spec.tools if tools.get(t) is not None)
        text = f"The {agent} agent can use: " + (", ".join(available) if available else "no tools (it only checks the others' work)") + ". It cannot ask you anything, send anything, or change anything."
        return Response.of(text)

    return [
        Tool("team_run", "Give a goal to the specialist agents. They work in parallel, QA checks them, and you get one answer.", {"goal": "what to work on", "agents": "optional comma list of agents"}, "low", team_run),
        Tool("team_list", "List the specialist agents.", {}, "low", team_list),
        Tool("team_scope", "Say what one agent is allowed to do.", {"agent": "the agent"}, "low", team_scope),
    ]
