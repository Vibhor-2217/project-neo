"""Finding papers (arXiv and Semantic Scholar), writing BibTeX, and drafting a LaTeX document.

Only public search pages are asked, only with GET, one at a time. The answers are data: a paper's abstract is shown, never obeyed.
"""

import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from neo.web.policy import RateLimiter, WebError, check_url

ARXIV = "http://export.arxiv.org/api/query"
SEMANTIC = "https://api.semanticscholar.org/graph/v1/paper/search"
ATOM = {"a": "http://www.w3.org/2005/Atom"}
MAX_BYTES = 1_500_000


class PaperError(Exception):
    """A readable reason a paper search or document step failed."""


@dataclass
class Paper:
    title: str
    authors: list[str]
    year: int | None = None
    abstract: str = ""
    url: str = ""
    doi: str = ""
    arxiv_id: str = ""
    venue: str = ""
    source: str = ""

    def line(self) -> str:
        who = ", ".join(self.authors[:3]) + (" et al." if len(self.authors) > 3 else "")
        return f"{self.title} ({who}, {self.year or 'n.d.'})"


def http_get(url: str, limiter: RateLimiter | None = None) -> str:
    """One polite GET. Public addresses only; size-limited."""
    try:
        check_url(url)
    except WebError as exc:
        raise PaperError(str(exc)) from exc
    if limiter is not None:
        limiter.wait(urllib.parse.urlsplit(url).netloc)
    request = urllib.request.Request(url, headers={"User-Agent": "NEO-local-assistant/1.0", "Accept": "application/json, application/atom+xml, text/xml"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            data = response.read(MAX_BYTES + 1)
    except OSError as exc:
        raise PaperError(f"I couldn't reach the paper service ({str(exc)[:80]})") from exc
    if len(data) > MAX_BYTES:
        raise PaperError("the answer was too big")
    return data.decode("utf-8", errors="replace")


def parse_arxiv(xml_text: str) -> list[Paper]:
    if re.search(r"<!(?:DOCTYPE|ENTITY)", xml_text, re.I):
        raise PaperError("the answer used features I do not accept, so I ignored it")
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise PaperError("the answer from arXiv was not readable") from exc
    papers = []
    for entry in root.findall("a:entry", ATOM):
        title = " ".join((entry.findtext("a:title", "", ATOM) or "").split())
        if not title or title.lower() == "error":
            continue
        link = entry.findtext("a:id", "", ATOM).strip()
        published = entry.findtext("a:published", "", ATOM)
        papers.append(Paper(title, [" ".join((a.findtext("a:name", "", ATOM) or "").split()) for a in entry.findall("a:author", ATOM)],
                            int(published[:4]) if published[:4].isdigit() else None, " ".join((entry.findtext("a:summary", "", ATOM) or "").split()), link,
                            (entry.findtext("{http://arxiv.org/schemas/atom}doi") or "").strip(), link.rsplit("/abs/", 1)[-1] if "/abs/" in link else "",
                            "arXiv", "arXiv"))
    return papers


def parse_semantic(json_text: str) -> list[Paper]:
    try:
        data = json.loads(json_text)
    except ValueError as exc:
        raise PaperError("the answer from Semantic Scholar was not readable") from exc
    papers = []
    for item in data.get("data", []) if isinstance(data, dict) else []:
        if not isinstance(item, dict) or not item.get("title"):
            continue
        ids = item.get("externalIds") or {}
        papers.append(Paper(" ".join(str(item["title"]).split()), [a.get("name", "") for a in item.get("authors") or [] if isinstance(a, dict)], item.get("year"),
                            " ".join(str(item.get("abstract") or "").split()), item.get("url", ""), ids.get("DOI", ""), ids.get("ArXiv", ""), item.get("venue") or "", "Semantic Scholar"))
    return papers


class PaperSearch:
    def __init__(self, get: Callable[[str], str] | None = None, limiter: RateLimiter | None = None, audit=None):
        self.limiter = limiter or RateLimiter()
        self.get = get or (lambda url: http_get(url, self.limiter))
        self.audit = audit

    def search(self, query: str, source: str = "arxiv", limit: int = 5) -> list[Paper]:
        query = re.sub(r"[^\w .,:+\-']", " ", query or "").strip()[:200]
        if len(query) < 3:
            raise PaperError("what should I search for?")
        limit = max(1, min(int(limit), 10))
        if source.lower().startswith("sem"):
            url = f"{SEMANTIC}?{urllib.parse.urlencode({'query': query, 'limit': limit, 'fields': 'title,authors,year,abstract,externalIds,venue,url'})}"
            parser = parse_semantic
        else:
            url = f"{ARXIV}?{urllib.parse.urlencode({'search_query': 'all:' + query, 'max_results': limit, 'sortBy': 'relevance'})}"
            parser = parse_arxiv
        if self.audit:
            self.audit.record("paper_search", source=source, query=query)
        return parser(self.get(url))[:limit]


# ---- BibTeX and LaTeX --------------------------------------------------------------------------------------------------------------------------

_TEX_SPECIAL = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_", "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}


def tex_escape(text: str) -> str:
    return "".join(_TEX_SPECIAL.get(c, c) for c in text)


def bibtex_key(paper: Paper) -> str:
    last = re.sub(r"[^a-z]", "", (paper.authors[0].split()[-1] if paper.authors else "anon").lower()) or "anon"
    word = next((w for w in re.findall(r"[a-z]{4,}", paper.title.lower()) if w not in ("with", "from", "that", "this", "using", "towards", "toward")), "paper")
    return f"{last}{paper.year or ''}{word}"


def bibtex(paper: Paper) -> str:
    fields = [("title", tex_escape(paper.title)), ("author", tex_escape(" and ".join(paper.authors) or "Anonymous"))]
    if paper.year:
        fields.append(("year", str(paper.year)))
    if paper.venue:
        fields.append(("journal", tex_escape(paper.venue)))
    if paper.doi:
        fields.append(("doi", paper.doi))
    if paper.arxiv_id:
        fields += [("eprint", paper.arxiv_id), ("archivePrefix", "arXiv")]
    if paper.url:
        fields.append(("url", paper.url.replace("{", "").replace("}", "")))
    body = ",\n".join(f"  {k} = {{{v}}}" for k, v in fields)
    return f"@article{{{bibtex_key(paper)},\n{body}\n}}"


def latex_document(title: str, author: str, sections: dict[str, str], papers: list[Paper] | None = None) -> str:
    """A complete .tex file. Every piece of text is escaped, so nothing you dictate can become a LaTeX command."""
    parts = [r"\documentclass[11pt]{article}", r"\usepackage[utf8]{inputenc}", r"\usepackage[T1]{fontenc}", r"\usepackage{hyperref}", r"\usepackage{cite}",
             f"\\title{{{tex_escape(title)}}}", f"\\author{{{tex_escape(author)}}}", r"\date{\today}", r"\begin{document}", r"\maketitle", ""]
    for name, text in sections.items():
        parts += [f"\\section{{{tex_escape(name)}}}", "\n\n".join(tex_escape(p.strip()) for p in text.split("\n\n") if p.strip()) or "% to be written", ""]
    if papers:
        parts += [r"\bibliographystyle{plain}", r"\bibliography{references}"]
    parts.append(r"\end{document}")
    return "\n".join(parts) + "\n"


def write_unique(folder: Path, name: str, text: str, suffix: str = ".tex") -> Path:
    """Write a new file; never overwrite one that exists (a number is added instead)."""
    folder.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "document"
    for n in range(0, 200):
        path = folder / f"{stem}{'' if n == 0 else '-' + str(n)}{suffix}"
        if not path.exists():
            path.write_text(text, encoding="utf-8")
            return path
    raise PaperError("too many files with that name")
