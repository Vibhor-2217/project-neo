"""Who is acting right now: the task and the agent that every audit line is stamped with.

A context variable follows the running code (including threads started with `contextvars.copy_context`),
so deep inside a tool the audit log still knows which task and which agent asked for the action.
"""

import contextvars
from contextlib import contextmanager

_task_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("neo_task_id", default=None)
_agent: contextvars.ContextVar[str | None] = contextvars.ContextVar("neo_agent", default=None)


def current() -> dict:
    """The task id and agent in effect, only the ones that are set."""
    found = {"task_id": _task_id.get(), "agent": _agent.get()}
    return {key: value for key, value in found.items() if value}


@contextmanager
def acting(task_id: str | None = None, agent: str | None = None):
    """Mark everything inside the block as done by this task and agent."""
    tokens = []
    if task_id is not None:
        tokens.append((_task_id, _task_id.set(task_id)))
    if agent is not None:
        tokens.append((_agent, _agent.set(agent)))
    try:
        yield
    finally:
        for variable, token in reversed(tokens):
            variable.reset(token)
