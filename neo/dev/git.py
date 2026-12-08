"""Git, safely: reading is free; making a local branch or a local commit asks first; there is no way to push, pull, fetch, reset,
checkout, merge, rebase, clean, or touch a remote. Only the commands on the allow-list can be built at all."""

import os
import re
import subprocess
import tempfile
from pathlib import Path


class GitError(Exception):
    """A readable reason a Git command could not be done."""


READ = {"status", "log", "diff", "branch", "rev-parse", "show", "ls-files", "shortlog"}
WRITE = {"commit", "branch"}                     # `branch` is read-only unless it is given a new name (see create_branch)
ALLOWED = READ | WRITE
_BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,60}$")
_NO_HOOKS = str(Path(tempfile.gettempdir()) / "neo-no-git-hooks")      # a folder with no hooks: a commit must not run scripts of unknown origin


class Repo:
    def __init__(self, path: Path, timeout: int = 20):
        self.path, self.timeout = Path(path), timeout

    def _git(self, *args: str) -> str:
        if not args or args[0] not in ALLOWED:
            raise GitError(f"I don't do 'git {args[0] if args else ''}'. I can only read a repository, make a local branch, or make a local commit")
        flags = list(args[1:])
        if args[0] == "commit" and "-m" in flags:                    # the text after -m is the message, not an option
            flags.pop(flags.index("-m") + 1)
            flags.remove("-m")
        denied = {"--force", "-f", "--hard", "--mirror", "--exec-path", "--amend", "--delete", "--move", "--copy", "-D", "-d", "-M", "-C", "-c"} | ({"-m"} if args[0] != "commit" else set())
        if any(a in denied or a.startswith(("--upload-pack", "--receive-pack", "--exec")) for a in flags):
            raise GitError("that option is not allowed")
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat", "GIT_OPTIONAL_LOCKS": "0"}
        try:
            done = subprocess.run(["git", "--no-pager", "-c", f"core.hooksPath={_NO_HOOKS}", "-c", "core.fsmonitor=false", *args], cwd=str(self.path), env=env,
                                  capture_output=True, text=True, timeout=self.timeout, encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except FileNotFoundError as exc:
            raise GitError("Git is not installed") from exc
        except subprocess.TimeoutExpired as exc:
            raise GitError("Git took too long") from exc
        if done.returncode != 0:
            message = [l for l in (done.stderr or done.stdout).strip().splitlines() if l.strip() and not l.startswith("On branch")]
            raise GitError(("not a Git repository" if message and "not a git repository" in message[0].lower() else message[0] if message else "Git failed")[:200])
        return done.stdout

    def is_repo(self) -> bool:
        try:
            return self._git("rev-parse", "--is-inside-work-tree").strip() == "true"
        except GitError:
            return False

    def status(self) -> str:
        branch = self._git("branch", "--show-current").strip() or "(detached)"
        changes = self._git("status", "--short", "--untracked-files=normal").strip()
        lines = changes.splitlines()
        return f"On branch {branch}. " + (f"{len(lines)} changed file{'s' if len(lines) != 1 else ''}:\n" + "\n".join(lines[:30]) if lines else "Nothing to commit, the working folder is clean.")

    def log(self, count: int = 8) -> str:
        count = max(1, min(int(count), 30))
        return self._git("log", f"-{count}", "--date=short", "--pretty=format:%h %ad %an: %s").strip() or "No commits yet."

    def diff(self, staged: bool = False) -> str:
        stat = self._git("diff", *(["--staged"] if staged else []), "--stat", "--no-color").strip()
        return stat or ("No staged changes." if staged else "No unstaged changes.")

    def branches(self) -> str:
        return self._git("branch", "--list", "--no-color").strip() or "No branches yet."

    def create_branch(self, name: str) -> str:
        """Make a new local branch at the current commit. It does not switch to it."""
        if not _BRANCH.match(name or "") or ".." in name or name.endswith(("/", ".lock", ".")):
            raise GitError("that is not a good branch name; use letters, numbers, dashes and slashes")
        self._git("branch", name)
        return name

    def commit(self, message: str, tracked_changes: bool = False) -> str:
        """A local commit of what is staged (or, with `tracked_changes`, of changes to files Git already tracks: never new files)."""
        message = (message or "").strip()
        if not 3 <= len(message) <= 200 or "\n" in message:
            raise GitError("give me a one-line commit message of 3 to 200 characters")
        args = ["commit", "-m", message, "--no-verify", "--no-gpg-sign"]
        if tracked_changes:
            args.append("-a")
        try:
            self._git(*args)
        except GitError as exc:
            if any(w in str(exc).lower() for w in ("nothing", "no changes", "not staged")):
                raise GitError("there is nothing to commit" + ("" if tracked_changes else " (nothing is staged; ask me to commit the tracked changes)")) from exc
            raise
        return self._git("log", "-1", "--pretty=format:%h %s").strip()
