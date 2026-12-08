"""The fourteen agents. Each has a fixed list of tools; it cannot call anything else, and it can only use tools that run without asking.

Anything an agent wants to do that would need your approval is handed back as a proposal instead. No agent can send, buy, delete,
move money, change a setting, or speak to you: the coordinator writes the only reply.
"""

import re
from pathlib import Path

from neo.agents.spec import AgentSpec, SharedContext, Step

_URL = re.compile(r"(?:https?://)?(?:[\w-]+\.)+(?:com|org|net|io|dev|edu|gov|in|co|ai)(?:/[^\s,;]*)?", re.I)
_PATH = re.compile(r"[A-Za-z]:\\[^\s\"'<>|?*,;]+(?: [^\s\"'<>|?*,;]+)*")


def paths_in(goal: str) -> list[Path]:
    """Full Windows paths named in the goal (agents never guess a path). A name with spaces is matched by the longest wording that exists."""
    found = []
    for match in _PATH.finditer(goal):
        words = match.group(0).rstrip(".").split(" ")
        candidates = [Path(" ".join(words[:n]).rstrip(".")) for n in range(len(words), 0, -1)]
        found.append(next((c for c in candidates if c.exists()), candidates[-1]))
    return found


def urls_in(goal: str) -> list[str]:
    return [m.group(0).rstrip(".,") for m in _URL.finditer(goal)]


def _topic(goal: str) -> str:
    """The goal without the team's own wording, to use as a question or search."""
    text = re.sub(r"^(?:please\s+)?(?:have|ask|get|let)\s+(?:the\s+)?(?:\w+\s+)?(?:team|agents?)\s+(?:to\s+)?", "", goal.strip(), flags=re.I)
    return re.sub(r"^(?:research|investigate|look into|find out(?: about)?)\s+", "", text, flags=re.I).strip(" .") or goal.strip()


def _research(goal, shared):
    return [Step("web_research", {"question": _topic(goal)}, "look it up with sources"), Step("memory_search", {"query": _topic(goal)}, "what I already know")]


def _learning(goal, shared):
    return [Step("memory_search", {"query": _topic(goal)}, "what you already know about it"), Step("web_research", {"question": f"explain {_topic(goal)}"}, "a sourced explanation")]


def _file_steps(goal, tool_for_file, tool_for_dir="list_folder"):
    steps = []
    for path in paths_in(goal)[:3]:
        if path.is_dir():
            steps.append(Step(tool_for_dir, {"path": str(path)}, "look at the folder"))
        elif path.exists():
            steps.append(Step(tool_for_file, {"path": str(path)}, "read the file"))
    return steps


def _coding(goal, shared):
    return _file_steps(goal, "read_file")


def _data(goal, shared):
    return _file_steps(goal, "read_file")


def _career(goal, shared):
    return [Step("resume_match", {}, "how your resume matches the job on the clipboard"), Step("list_applications", {}, "where your applications stand")]


def _browser(goal, shared):
    urls = urls_in(goal)
    if urls:
        return [Step("web_open", {"url": urls[0]}, "open the page"), Step("web_read", {}, "read it")]
    return [Step("web_search", {"query": _topic(goal)}, "search")]


def _computer(goal, shared):
    return [Step("system_status", {}, "machine health"), Step("list_processes", {"sort": "memory", "limit": 5}, "what uses the most memory"), Step("diagnose", {"area": "all"}, "checks")]


def _vision(goal, shared):
    steps = []
    for path in paths_in(goal)[:2]:
        if path.is_file():
            steps += [Step("describe_image", {"path": str(path)}, "what is in the picture"), Step("read_image_text", {"path": str(path)}, "any text in it")]
    return steps or [Step("screenshot", {}, "look at the screen")]


def _security(goal, shared):
    return [Step("diagnose", {"area": "all"}, "health checks"), Step("list_processes", {"sort": "cpu", "limit": 8}, "busiest programs"), Step("network_status", {}, "network state")]


def _finance(goal, shared):
    return [Step("understand_document", {"path": str(p)}, "read the statement or invoice") for p in paths_in(goal)[:2] if p.is_file()]


def _communication(goal, shared):
    steps = []
    if re.search(r"\b(?:inbox|unread|new mail|emails? (?:from|about))\b", goal, re.I):
        steps.append(Step("mail_unread", {}, "what is waiting"))
    if re.search(r"\b(?:draft|write|compose|reply|email|message)\b", goal, re.I):
        known = shared.get("research")[:600]
        points = _topic(goal) + (f"\n\nBackground from research:\n{known}" if known else "")
        steps.append(Step("draft_email", {"to": "", "subject": "", "points": points}, "a draft for you to review (never sent)"))
    return steps


def _project(goal, shared):
    return [Step("task_list", {}), Step("agenda", {"day": "today"}), Step("week_ahead", {}), Step("goal_status", {})]


def _assistant(goal, shared):
    return [Step("briefing", {}, "the day at a glance")]


def _tools(*names: str) -> frozenset:
    return frozenset(names)


TEAM: dict[str, AgentSpec] = {spec.name: spec for spec in [
    AgentSpec("research", "Finds and checks information, with sources.", _tools("web_research", "web_search", "web_summarise", "web_open", "web_read", "api_get", "memory_search", "recall", "paper_search", "paper_bibtex"),
              ("research", "investigate", "look into", "find out", "sources", "compare", "what do we know"), plan=_research),
    AgentSpec("coding", "Reads code and project folders.", _tools("read_file", "list_folder", "find_files", "search_files", "summarize", "code_outline", "code_find", "code_todos", "code_tests_find", "bandit_scan", "git_status", "git_log", "git_diff"),
              ("code", "bug", "function", "repository", "repo", "python file", "refactor", "script"), plan=_coding),
    AgentSpec("data_science", "Looks at data files and models.", _tools("read_file", "find_files", "data_profile", "data_describe", "data_query", "ml_baseline"),
              ("csv", "dataset", "data set", "statistics", "model", "predict", "correlation", "pandas"), plan=_data),
    AgentSpec("career", "Resume, applications and interview preparation.", _tools("resume_match", "list_applications", "log_application", "update_application", "draft_cover_letter"),
              ("resume", "cv", "job", "application", "interview", "cover letter", "career"), plan=_career),
    AgentSpec("browser", "Opens and reads web pages.", _tools("web_open", "web_read", "web_follow", "web_tabs", "web_summarise", "web_search", "watch_list", "watch_check"),
              ("website", "web page", "webpage", "open the site", "browse", "url", "http"), plan=_browser),
    AgentSpec("computer", "Looks at the state of this computer.", _tools("system_status", "list_processes", "process_info", "list_windows", "active_window", "battery", "network_status", "diagnose", "find_files", "list_folder", "organise_preview"),
              ("computer", "laptop", "slow", "memory", "cpu", "disk", "battery", "processes", "running", "performance"), plan=_computer),
    AgentSpec("vision", "Looks at pictures, documents and the screen.", _tools("screenshot", "describe_image", "read_image_text", "detect_objects", "understand_document", "read_chart", "compare_images", "ui_elements", "summarise_video"),
              ("picture", "image", "photo", "screenshot", "screen", "scan", "chart", "diagram"), plan=_vision),
    AgentSpec("security", "Looks for risk. Reports, never changes.", _tools("diagnose", "list_processes", "process_info", "network_status", "activity_report", "system_status",
                                                                          "sec_processes", "sec_network", "sec_integrity_check", "sec_url_check", "sec_logins", "sec_backups", "sec_review"),
              ("security", "suspicious", "malware", "virus", "safe", "phishing", "breach", "intruder", "hacked"), plan=_security),
    AgentSpec("finance", "Reads financial documents. Read-only: never trades or pays.", _tools("understand_document", "read_file", "fin_summary", "fin_categories", "fin_trend"),
              ("finance", "budget", "spending", "expenses", "invoice", "statement", "salary", "tax"), plan=_finance),
    AgentSpec("communication", "Drafts messages. Cannot send.", _tools("draft_email", "draft_cover_letter", "show_draft", "mail_unread", "mail_read", "mail_summarise", "mail_search"),
              ("draft", "email", "reply", "message", "write to", "letter"), after=("research",), plan=_communication),
    AgentSpec("learning", "Explains things and connects them to what you know.", _tools("memory_search", "recall", "memory_stats", "summarize", "web_summarise", "web_research"),
              ("learn", "explain", "teach", "understand", "study", "revise"), plan=_learning),
    AgentSpec("project_manager", "Tasks, calendar and goals.", _tools("task_add", "task_list", "task_done", "task_overdue", "agenda", "next_event", "week_ahead", "goal_status", "habit_status", "followup", "weekly_summary", "memory_project"),
              ("project", "plan my", "deadline", "schedule", "milestone", "tasks", "to-do", "priorities"), plan=_project),
    AgentSpec("qa", "Checks the other agents' work. Has no tools of its own.", frozenset(), ("verify", "double-check", "double check"), plan=lambda goal, shared: []),
    AgentSpec("personal_assistant", "Your day: briefing, calendar, tasks, free time.", _tools("briefing", "agenda", "next_event", "task_list", "find_free_time", "propose_meeting", "weekly_summary", "list_timers"),
              ("my day", "today", "morning", "briefing", "what's up", "catch me up"), plan=_assistant),
]}

NAMES = tuple(TEAM)
assert len(NAMES) == 14
