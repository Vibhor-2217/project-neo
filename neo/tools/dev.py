"""Tools for engineering, research and data. Reading is low risk; running a project's tests, making a branch or a commit, and compiling LaTeX ask first."""

import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from neo.dev import code, data, finance, papers
from neo.dev.git import GitError, Repo
from neo.response import Response
from neo.tools import Tool, ToolError


@dataclass
class DevEnv:
    papers: papers.PaperSearch
    data_dir: Path
    found: list = field(default_factory=list)            # the papers last listed, so "bibtex for paper 2" means something
    which: Callable[[str], str | None] = shutil.which
    run: Callable = subprocess.run
    author: str = ""
    last_tests: dict = field(default_factory=dict)


def build_dev_tools(env: DevEnv) -> list[Tool]:
    def guard(function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        except (code.CodeError, GitError, data.DataError, papers.PaperError) as exc:
            raise ToolError(str(exc)) from exc

    def need_dir(path: str) -> Path:
        folder = Path(path)
        if not folder.is_dir():
            raise ToolError("that is not a folder")
        return folder

    def need_file(path: str) -> Path:
        file = Path(path)
        if not file.is_file():
            raise ToolError("that is not a file")
        return file

    # ---- code -----------------------------------------------------------------------------------------------------------------------
    def code_outline(path: str) -> Response:
        text = guard(code.outline, need_file(path))
        return Response(text, text.splitlines()[0] + ". " + (f"It has {len(text.splitlines()) - 1} top-level items." if len(text.splitlines()) > 1 else ""))

    def code_find(query: str, folder: str) -> Response:
        hits = guard(code.find_symbol, need_dir(folder), query)
        if not hits:
            return Response.of(f"I found no use of {query} in that folder.")
        root = Path(folder)
        lines = [f"{h.kind}: {h.file.relative_to(root)}:{h.line}  {h.text}" for h in hits]
        defined = [h for h in hits if h.kind == "definition"]
        return Response("\n".join(lines), f"{query} is defined in {defined[0].file.name}, line {defined[0].line}, and used {len(hits) - len(defined)} more times." if defined
                        else f"I found {len(hits)} uses of {query} but no definition.")

    def code_todos(folder: str) -> Response:
        found = guard(code.todos, need_dir(folder))
        if not found:
            return Response.of("There are no TODO notes in that folder.")
        root = Path(folder)
        return Response("\n".join(f"{h.file.relative_to(root)}:{h.line}  {h.text}" for h in found), f"I found {len(found)} TODO notes.")

    def code_tests_find(path: str) -> Response:
        found = code.tests_for(need_file(path))
        if not found:
            return Response.of("I can't find any tests for that file. Writing some would be a good idea.")
        return Response("\n".join(str(f) for f in found), f"{len(found)} test file{'s' if len(found) != 1 else ''} cover it, starting with {found[0].name}.")

    def bandit_scan(path: str) -> Response:
        target = Path(path)
        if not target.exists():
            raise ToolError("that does not exist")
        result = guard(code.bandit_scan, target)
        counts = result["counts"]
        head = f"Security scan: {counts['HIGH']} high, {counts['MEDIUM']} medium, {counts['LOW']} low."
        lines = [f"{i['severity']} {Path(i['file']).name}:{i['line']} {i['test']}: {i['what']}" for i in result["issues"][:25]]
        spoken = head + (f" The most serious is {result['issues'][0]['what']}" if result["issues"] else " Nothing found.")
        return Response("\n".join([head] + lines + ["(A scanner finds patterns, not proof: some findings are harmless.)"]), spoken)

    def run_tests(folder: str) -> Response:
        passed, tail = code.run_tests(need_dir(folder))
        return Response(("The tests passed.\n" if passed else "The tests failed.\n") + tail, "The tests passed." if passed else "The tests failed.")

    # ---- git ------------------------------------------------------------------------------------------------------------------------
    def repo(path: str) -> Repo:
        r = Repo(need_dir(path))
        if not r.is_repo():
            raise ToolError("that folder is not a Git repository")
        return r

    def git_status(path: str) -> Response:
        text = guard(repo(path).status)
        return Response(text, text.splitlines()[0])

    def git_log(path: str, count: int = 8) -> Response:
        text = guard(repo(path).log, count)
        return Response(text, f"The latest commit is: {text.splitlines()[0][8:]}" if text.splitlines() else "No commits yet.")

    def git_diff(path: str, staged: bool = False) -> Response:
        text = guard(repo(path).diff, bool(staged))
        return Response.of(text) if "\n" not in text else Response(text, text.splitlines()[-1])

    def git_branch(path: str, name: str) -> Response:
        made = guard(repo(path).create_branch, name)
        return Response.of(f"Created the local branch {made}. I did not switch to it, and I never push.")

    def git_commit(path: str, message: str, tracked_changes: bool = False) -> Response:
        done = guard(repo(path).commit, message, bool(tracked_changes))
        return Response.of(f"Committed locally: {done}. I never push; that is up to you.")

    # ---- research -------------------------------------------------------------------------------------------------------------------
    def paper_search(query: str, source: str = "arxiv") -> Response:
        found = guard(env.papers.search, query, source)
        env.found = found
        if not found:
            return Response.of("I found no papers for that.")
        lines = [f"{n}. {p.line()} [{p.source}]\n   {p.abstract[:240]}{'...' if len(p.abstract) > 240 else ''}\n   {p.url}" for n, p in enumerate(found, 1)]
        return Response("\n".join(lines) + "\n(Abstracts are quoted from the service. I have not read the full papers.)", f"I found {len(found)} papers. The first is {found[0].title}.")

    def paper_bibtex(number: int = 0) -> Response:
        if not env.found:
            raise ToolError("search for papers first")
        chosen = env.found if not int(number) else env.found[int(number) - 1:int(number)]
        if not chosen:
            raise ToolError(f"there is no paper number {number}")
        entries = "\n\n".join(papers.bibtex(p) for p in chosen)
        path = papers.write_unique(env.data_dir / "latex", "references", entries + "\n", ".bib")
        return Response(entries + f"\n\nSaved to {path}", f"I made {len(chosen)} BibTeX entr{'ies' if len(chosen) != 1 else 'y'} and saved them.")

    def latex_draft(title: str, sections: str = "") -> Response:
        names = [s.strip() for s in re.split(r"[;,|]", sections) if s.strip()] or ["Introduction", "Background", "Method", "Results", "Conclusion"]
        body = {name.title(): "" for name in names[:12]}
        text = papers.latex_document(title.strip() or "Untitled", env.author, body, env.found or None)
        folder = env.data_dir / "latex"
        stem = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:30] or "draft"
        unique = next(folder / (stem if n == 0 else f"{stem}-{n}") for n in range(200) if not (folder / (stem if n == 0 else f"{stem}-{n}")).exists())
        unique.mkdir(parents=True)
        (unique / "main.tex").write_text(text, encoding="utf-8")
        if env.found:
            (unique / "references.bib").write_text("\n\n".join(papers.bibtex(p) for p in env.found) + "\n", encoding="utf-8")
        env.last_tests["latex"] = unique / "main.tex"
        return Response(f"Wrote {unique / 'main.tex'}\n\n{text}", f"I wrote a LaTeX skeleton with {len(body)} sections in {unique.name}. Say compile the latex to make a PDF.")

    def latex_compile() -> Response:
        tex = env.last_tests.get("latex")
        if tex is None or not Path(tex).exists():
            raise ToolError("write a LaTeX draft first")
        exe = env.which("pdflatex")
        if not exe:
            raise ToolError("LaTeX is not installed on this computer. Install MiKTeX, then ask again; the .tex file is ready")
        try:
            done = env.run([exe, "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", tex.name], cwd=str(tex.parent), capture_output=True, text=True, timeout=90,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired as exc:
            raise ToolError("LaTeX took too long") from exc
        pdf = tex.with_suffix(".pdf")
        if done.returncode != 0 or not pdf.exists():
            raise ToolError("LaTeX reported an error: " + " ".join((done.stdout or "").splitlines()[-3:])[:200])
        return Response.of(f"Compiled {pdf}")

    # ---- data -----------------------------------------------------------------------------------------------------------------------
    def data_profile(path: str) -> Response:
        text = data.profile(guard(data.load_table, need_file(path)))
        return Response(text, text.splitlines()[0] + ".")

    def data_describe(path: str) -> Response:
        text = data.describe(guard(data.load_table, need_file(path)))
        return Response(text, "Here are the statistics for the number columns.")

    def data_query(path: str, query: str) -> Response:
        columns, rows, more = guard(data.sql_query, need_file(path), query)
        text = data.format_rows(columns, rows, more)
        return Response(text, f"The query returned {len(rows)}{'+' if more else ''} row{'s' if len(rows) != 1 else ''}.")

    def ml_baseline(path: str, target: str, minutes: float = 0.5) -> Response:
        text = guard(data.baseline_model, guard(data.load_table, need_file(path)), target, float(minutes))
        return Response(text, text.splitlines()[-3] if len(text.splitlines()) > 3 else text)

    # ---- finance (read-only) -----------------------------------------------------------------------------------------------------
    def fin(path: str):
        return guard(finance.read_transactions, need_file(path))

    def fin_summary(path: str) -> Response:
        text = finance.summary(fin(path))
        return Response(text, " ".join(text.splitlines()[:2]))

    def fin_categories(path: str) -> Response:
        text = finance.by_category(fin(path))
        return Response(text, "Your biggest spending category is " + text.splitlines()[0].replace(":", ", ") + "." if "\n" in text else text)

    def fin_trend(path: str) -> Response:
        text = finance.trend(fin(path))
        return Response(text, text.splitlines()[-1])

    return [
        Tool("code_outline", "Outline a source file: imports, classes, functions.", {"path": "source file"}, "low", code_outline, path_kind="file"),
        Tool("code_find", "Find where a function, class or variable is defined and used.", {"query": "the name", "folder": "project folder"}, "low", code_find),
        Tool("code_todos", "List TODO and FIXME notes in a project.", {"folder": "project folder"}, "low", code_todos),
        Tool("code_tests_find", "Find the tests that cover a source file.", {"path": "source file"}, "low", code_tests_find, path_kind="file"),
        Tool("bandit_scan", "Scan Python code for security problems (reads, never runs).", {"path": "file or folder"}, "low", bandit_scan, path_kind="any"),
        Tool("run_tests", "Run a project's own tests.", {"folder": "project folder"}, "medium", run_tests, ask=lambda a: "Run this project's tests? That runs its code."),
        Tool("git_status", "Show the Git status of a project.", {"path": "project folder"}, "low", git_status),
        Tool("git_log", "Show recent Git commits.", {"path": "project folder", "count": "how many"}, "low", git_log),
        Tool("git_diff", "Show a summary of changes in a project.", {"path": "project folder", "staged": "true for staged changes"}, "low", git_diff),
        Tool("git_branch", "Make a new local branch (does not switch to it).", {"path": "project folder", "name": "branch name"}, "medium", git_branch,
             ask=lambda a: f"Create the local branch {a.get('name')}?"),
        Tool("git_commit", "Make a local commit (never pushes).", {"path": "project folder", "message": "one line", "tracked_changes": "include changed tracked files"}, "medium", git_commit,
             ask=lambda a: f"Commit locally with the message '{a.get('message')}'? I will not push."),
        Tool("paper_search", "Search arXiv or Semantic Scholar for papers.", {"query": "topic", "source": "arxiv or semantic"}, "low", paper_search),
        Tool("paper_bibtex", "Make BibTeX for papers from the last search.", {"number": "paper number, 0 for all"}, "low", paper_bibtex),
        Tool("latex_draft", "Write a LaTeX skeleton (a new folder in NEO's data).", {"title": "title", "sections": "section names"}, "low", latex_draft),
        Tool("latex_compile", "Compile the last LaTeX draft to PDF.", {}, "medium", latex_compile, ask=lambda a: "Compile the LaTeX draft with pdflatex?"),
        Tool("data_profile", "Profile a data file: rows, columns, missing values, outliers.", {"path": "csv, excel or json file"}, "low", data_profile, path_kind="file"),
        Tool("data_describe", "Statistics for the number columns of a data file.", {"path": "data file"}, "low", data_describe, path_kind="file"),
        Tool("data_query", "Ask a data file or database a SELECT question (read-only).", {"path": "data file or database", "query": "a SELECT statement; a table file is the table 'data'"}, "low", data_query, path_kind="file"),
        Tool("ml_baseline", "Fit quick baseline models within a time budget.", {"path": "data file", "target": "column to predict", "minutes": "time budget"}, "low", ml_baseline, path_kind="file"),
        Tool("fin_summary", "Summarise a bank or card statement CSV (read-only).", {"path": "statement csv"}, "low", fin_summary, path_kind="file"),
        Tool("fin_categories", "Spending by category from a statement CSV.", {"path": "statement csv"}, "low", fin_categories, path_kind="file"),
        Tool("fin_trend", "Monthly spending trend from a statement CSV.", {"path": "statement csv"}, "low", fin_trend, path_kind="file"),
    ]
