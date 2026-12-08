"""Understanding code without running it: an outline of a file, where a name is defined or used, TODO notes, which tests cover a module,
and a security scan with bandit. Running a project's tests is a separate step that asks first."""

import ast
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "env", "dist", "build", ".mypy_cache", ".pytest_cache", "site-packages", ".idea", ".vscode"}
CODE_SUFFIXES = {".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".cs", ".go", ".rs", ".cpp", ".c", ".h", ".rb", ".php", ".kt", ".swift", ".sh", ".ps1", ".sql"}
MAX_FILE_BYTES = 1_000_000
MAX_FILES = 3000


class CodeError(Exception):
    """A readable reason the code tool could not do its job."""


def iter_code(folder: Path):
    """Code files under a folder, skipping dependency and build folders, with limits so a huge tree cannot hang NEO."""
    count = 0
    stack = [Path(folder)]
    while stack:
        here = stack.pop()
        try:
            entries = sorted(here.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.is_dir():
                if entry.name not in SKIP_DIRS and not entry.name.startswith("."):
                    stack.append(entry)
            elif entry.suffix.lower() in CODE_SUFFIXES:
                try:
                    if entry.stat().st_size > MAX_FILE_BYTES:
                        continue
                except OSError:
                    continue
                count += 1
                if count > MAX_FILES:
                    return
                yield entry


def read_code(path: Path) -> str:
    try:
        if Path(path).stat().st_size > MAX_FILE_BYTES * 3:
            raise CodeError("that file is too big to read")
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise CodeError(f"I couldn't read it ({exc.strerror or exc})") from exc


# ---- outline ----------------------------------------------------------------------------------------------------------------------------

def _py_outline(text: str) -> list[str]:
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        return [f"The file has a syntax error on line {exc.lineno}: {exc.msg}"]
    lines = []
    imports = sorted({(n.module or "").split(".")[0] if isinstance(n, ast.ImportFrom) else a.name.split(".")[0]
                      for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in (n.names[:1] if isinstance(n, ast.ImportFrom) else n.names)} - {""})
    if imports:
        lines.append("Imports: " + ", ".join(imports[:25]))
    doc = ast.get_docstring(tree)
    if doc:
        lines.append("Purpose: " + doc.strip().splitlines()[0][:160])
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            methods = [n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            lines.append(f"class {node.name} (line {node.lineno})" + (": " + ", ".join(methods[:12]) + (" ..." if len(methods) > 12 else "") if methods else ""))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = ", ".join(a.arg for a in node.args.args[:6])
            lines.append(f"{'async ' if isinstance(node, ast.AsyncFunctionDef) else ''}def {node.name}({args}) (line {node.lineno})")
    return lines


_JS = re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\s*\*?\s*(\w+)|class\s+(\w+)|(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*=>)", re.M)
_GENERIC = re.compile(r"^\s*(?:public|private|protected|static|func|fn|def|class|interface|struct|impl)\b.*?\b(\w+)\s*[({<:]", re.M)


def outline(path: Path) -> str:
    path = Path(path)
    text = read_code(path)
    if path.suffix.lower() == ".py":
        lines = _py_outline(text)
    elif path.suffix.lower() in (".js", ".ts", ".tsx", ".jsx"):
        lines = [f"{'class' if m.group(2) else 'function'} {m.group(1) or m.group(2) or m.group(3)} (line {text[:m.start()].count(chr(10)) + 1})" for m in _JS.finditer(text)][:60]
    else:
        lines = [f"{m.group(1)} (line {text[:m.start()].count(chr(10)) + 1})" for m in _GENERIC.finditer(text)][:60]
    total = text.count("\n") + 1
    head = f"{path.name}: {total} lines"
    return "\n".join([head] + (lines or ["No functions or classes found."]))


# ---- finding ----------------------------------------------------------------------------------------------------------------------------

@dataclass
class Hit:
    file: Path
    line: int
    text: str
    kind: str                 # "definition" or "use"


def find_symbol(folder: Path, name: str, limit: int = 25) -> list[Hit]:
    if not re.fullmatch(r"[\w.$]{1,80}", name or ""):
        raise CodeError("give me a function, class or variable name")
    word = re.compile(rf"(?<![\w.]){re.escape(name)}(?!\w)")
    definition = re.compile(rf"^\s*(?:export\s+|async\s+|public\s+|private\s+|static\s+)*(?:def|class|function|func|fn|const|let|var|interface|struct)\s+{re.escape(name)}\b")
    hits: list[Hit] = []
    for file in iter_code(folder):
        try:
            for number, line in enumerate(file.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                if word.search(line):
                    hits.append(Hit(file, number, line.strip()[:160], "definition" if definition.match(line) else "use"))
        except OSError:
            continue
        if len(hits) > limit * 8:
            break
    hits.sort(key=lambda h: (h.kind != "definition", str(h.file), h.line))
    return hits[:limit]


_TODO = re.compile(r"(?:#|//|/\*|--|<!--)\s*(TODO|FIXME|HACK|XXX)\b[:\s-]*(.*)", re.I)


def todos(folder: Path, limit: int = 40) -> list[Hit]:
    found: list[Hit] = []
    for file in iter_code(folder):
        try:
            for number, line in enumerate(file.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                m = _TODO.search(line)
                if m:
                    found.append(Hit(file, number, f"{m.group(1).upper()}: {m.group(2).strip()[:120]}", "use"))
        except OSError:
            continue
        if len(found) >= limit:
            break
    return found[:limit]


def tests_for(path: Path) -> list[Path]:
    """Test files that look like they cover this module: test_<name>.py or <name>_test.py anywhere in the project, or that import it."""
    path = Path(path)
    root = path.parent
    for parent in [path.parent, *path.parents]:               # the project root: the nearest folder with .git or pyproject or setup
        if any((parent / marker).exists() for marker in (".git", "pyproject.toml", "setup.py", "package.json")):
            root = parent
            break
    stem = path.stem
    found = []
    for file in iter_code(root):
        name = file.name.lower()
        if file == path:
            continue
        if name in (f"test_{stem}.py".lower(), f"{stem}_test.py".lower(), f"{stem}.test.js".lower(), f"{stem}.spec.ts".lower(), f"{stem}.test.ts".lower()):
            found.append(file)
        elif file.suffix == ".py" and ("test" in name) and re.search(rf"\b(?:from|import)\s+[\w.]*\b{re.escape(stem)}\b", file.read_text(encoding="utf-8", errors="ignore")):
            found.append(file)
    return sorted(set(found))[:20]


# ---- security scan and tests ----------------------------------------------------------------------------------------------------------------

def bandit_scan(target: Path, timeout: int = 90) -> dict:
    """Run bandit (a static scanner: it reads code, it never runs it)."""
    target = Path(target)
    command = [sys.executable, "-m", "bandit", "-q", "-f", "json", "-r" if target.is_dir() else "--", str(target)]
    if target.is_dir():
        command += ["-x", ",".join(f"*/{d}" for d in SKIP_DIRS)]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired as exc:
        raise CodeError("the scan took too long") from exc
    except OSError as exc:
        raise CodeError("bandit is not installed (pip install bandit)") from exc
    try:
        data = json.loads(done.stdout or "{}")
    except ValueError as exc:
        raise CodeError("bandit gave an answer I couldn't read") from exc
    results = data.get("results", [])
    counts = {level: sum(1 for r in results if r.get("issue_severity") == level) for level in ("HIGH", "MEDIUM", "LOW")}
    return {"counts": counts, "issues": [{"file": r.get("filename", ""), "line": r.get("line_number"), "severity": r.get("issue_severity"), "what": r.get("issue_text", ""),
                                          "test": r.get("test_id", "")} for r in sorted(results, key=lambda r: ("HIGH", "MEDIUM", "LOW").index(r.get("issue_severity", "LOW")))],
            "files": len(data.get("metrics", {})) - 1 if data.get("metrics") else 0}


def run_tests(folder: Path, timeout: int = 180) -> tuple[bool, str]:
    """Run a project's own tests (pytest). This runs the project's code, so the tool asks first."""
    try:
        done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "--no-header", "-p", "no:cacheprovider"], cwd=str(folder), capture_output=True, text=True,
                              timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return False, f"The tests did not finish in {timeout} seconds, so I stopped them."
    tail = "\n".join((done.stdout or "").strip().splitlines()[-12:])
    return done.returncode == 0, tail or (done.stderr or "").strip()[-600:] or "No output."
