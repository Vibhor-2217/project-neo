"""Safety policy: decides whether a requested action may run.

The brain (LLM) only *proposes* actions. This module is the gate that decides.
Rules, in order:
  1. Any path must be inside an allowed folder, otherwise DENY. Tools that only read (READ_TOOLS: list, read, open to view, search,
     describe) may use any readable folder (the whole laptop, by the owner's decision of 28 Nov 2026) except the secret stores;
     every tool that changes a file stays inside the folders where changes are allowed (Desktop, Documents, Downloads).
  2. Any app must be on the allowlist, otherwise DENY.
  3. Medium-risk tools need a human "yes" first (CONFIRM).
  4. High-risk tools need the exact phrase "I confirm" (CONFIRM_VOICE).
  5. Everything else is ALLOW.
Nothing here can be loosened while NEO runs: the allowed folders and apps are fixed when the policy is built.
"""

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Iterable


# Arguments that hold a file or folder. All of them must be inside the allowed folders.
PATH_KEYS = ("path", "src", "dst", "folder", "source", "destination")

# Tools that only read or show what is there. They may read anywhere readable; nothing else may leave the change folders.
READ_TOOLS = frozenset({
    "list_folder", "read_file", "open_file", "open_folder", "find_files", "search_files", "close_folder", "close_file",
    "code_find", "code_outline", "code_tests_find", "code_todos", "bandit_scan", "compare_images", "data_describe", "data_profile",
    "data_query", "describe_image", "detect_objects", "read_chart", "read_image_text", "summarise_video", "summarize",
    "understand_document", "fin_categories", "fin_summary", "fin_trend", "git_diff", "git_log", "git_status", "organise_preview",
})


class Verdict(str, Enum):
    ALLOW = "allow"                    # runs at once
    CONFIRM = "confirm"                # a yes (spoken or typed) first
    CONFIRM_VOICE = "confirm_voice"    # the exact phrase "I confirm" first: for high-risk actions
    DENY = "deny"                      # never runs

    @property
    def rank(self) -> int:
        return ("allow", "confirm", "confirm_voice", "deny").index(self.value)


def strictest(*verdicts: "Verdict") -> "Verdict":
    """The most restrictive of several verdicts. Anything that adds a rule can only make an action stricter."""
    return max(verdicts, key=lambda verdict: verdict.rank)


@dataclass(frozen=True)
class PolicyDecision:
    verdict: Verdict
    reason: str


class SafetyPolicy:
    def __init__(self, allowed_roots: Iterable[Path], apps: dict[str, str], read_roots: Iterable[Path] | None = None,
                 secret_paths: Iterable[Path] = (), secret_suffixes: Iterable[str] = (), secret_names: Iterable[str] = ()):
        self._roots = tuple(Path(r).expanduser().resolve() for r in allowed_roots)
        self._read_roots = tuple(Path(r).expanduser().resolve() for r in read_roots) if read_roots is not None else self._roots
        self._secrets = tuple(Path(s).expanduser().resolve() for s in secret_paths)
        self._secret_suffixes = frozenset(s.lower() for s in secret_suffixes)
        self._secret_names = frozenset(n.lower() for n in secret_names)
        self._apps = frozenset(name.lower() for name in apps)

    @property
    def roots(self) -> list[Path]:
        """The allowed folders. A fresh list each time: changing it changes nothing."""
        return list(self._roots)

    @property
    def apps(self) -> frozenset:
        return self._apps

    def is_inside_allowed_roots(self, path: str) -> bool:
        # resolve() turns "..", symlinks and relative paths into a real absolute path,
        # so "Desktop/../../Windows" is caught here.
        target = Path(path).expanduser().resolve()
        return any(target == root or root in target.parents for root in self.roots)

    def is_secret(self, path: str) -> bool:
        """Keys, saved passwords, cookies, Windows credentials and registry files: never read, wherever they are."""
        target = Path(path).expanduser().resolve()
        if target.suffix.lower() in self._secret_suffixes or target.name.lower() in self._secret_names:
            return True
        return any(target == secret or secret in target.parents for secret in self._secrets)

    def can_read(self, path: str) -> bool:
        target = Path(path).expanduser().resolve()
        inside = any(target == root or root in target.parents for root in self._read_roots)
        return inside and not self.is_secret(path)

    def check(self, tool_name: str, risk: str, args: dict) -> PolicyDecision:
        reading = tool_name in READ_TOOLS
        for key in PATH_KEYS:                       # every argument that names a file or folder is checked, not only "path"
            if tool_name == "plan_trip" and key == "destination":
                continue  # a city name, never passed to a filesystem API
            if key in args and str(args[key]).strip():
                path = str(args[key])
                # A relative path like "explorer" would be resolved against the program's
                # own folder, which can be inside an allowed root. Refuse it instead.
                if not Path(path).is_absolute():
                    return PolicyDecision(Verdict.DENY, f"I couldn't find '{path}' in your allowed folders")
                if reading and self.is_secret(path):
                    return PolicyDecision(Verdict.DENY, f"'{Path(path).name}' holds keys or saved passwords, so I never read it")
                if reading and not self.can_read(path):
                    return PolicyDecision(Verdict.DENY, f"'{path}' is outside the drives I may read")
                if not reading and not self.is_inside_allowed_roots(path):
                    return PolicyDecision(Verdict.DENY, f"'{path}' is outside the folders where I may change things (Desktop, Documents, Downloads)")
        if "app" in args and str(args["app"]).lower() not in self.apps:
            return PolicyDecision(Verdict.DENY, f"'{args['app']}' is not on the app allowlist")
        if risk == "high":
            return PolicyDecision(Verdict.CONFIRM_VOICE, f"'{tool_name}' is high-risk and needs your exact confirmation")
        if risk == "medium":
            return PolicyDecision(Verdict.CONFIRM, f"'{tool_name}' changes something on your computer")
        return PolicyDecision(Verdict.ALLOW, "low-risk and within the allowed scope")
