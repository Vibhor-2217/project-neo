"""The job-hunt copilot's two local tools: an application tracker and a resume-versus-job match.

Everything stays on this laptop. The match is a keyword overlap, a fair way to see which of the
employer's own words your resume never uses. It is not a quality score, and NEO never invents
experience: it only points at words, and you add them if (and only if) they are true.
"""

import json
import re
from urllib.parse import quote_plus
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

from neo.core.atomic import keep_damaged, write_text_atomic

STATUSES = ("wishlist", "applied", "screening", "interview", "offer", "rejected", "withdrawn")
FOLLOW_UP_AFTER_DAYS = 7
_COMPANY_FILLER = {"the", "a", "an", "inc", "ltd", "llc", "pvt", "private", "limited", "corp", "corporation", "company", "co"}


def _company_key(name: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", name.lower()) if w not in _COMPANY_FILLER}


class JobTracker:
    def __init__(self, path: Path, today: Callable[[], date] = date.today):
        self.path = Path(path)
        self.today = today
        self._jobs: list[dict] = []
        self._load()

    def add(self, company: str, role: str = "", status: str = "applied") -> dict:
        company, role = company.strip(), role.strip()
        if not company:
            raise ValueError("which company?")
        now = self.today().isoformat()
        for job in self._jobs:                      # the same company and role is one application
            if _company_key(job["company"]) == _company_key(company) and job["role"].lower() == role.lower():
                job.update(status=status, updated_on=now)
                self._save()
                return job
        job = {"id": max((j["id"] for j in self._jobs), default=0) + 1, "company": company, "role": role,
               "status": status, "applied_on": now, "updated_on": now}
        self._jobs.append(job)
        self._save()
        return job

    def find(self, company: str) -> list[dict]:
        """Applications whose company name contains all the words said, most recent first."""
        wanted = _company_key(company)
        if not wanted:
            return []
        found = [j for j in self._jobs if wanted <= _company_key(j["company"])]
        return sorted(found, key=lambda j: j["updated_on"], reverse=True)

    def update(self, company: str, status: str) -> dict | None:
        if status not in STATUSES:
            raise ValueError(f"status must be one of {', '.join(STATUSES)}")
        found = self.find(company)
        if not found:
            return None
        found[0].update(status=status, updated_on=self.today().isoformat())
        self._save()
        return found[0]

    def by_status(self, status: str | None = None) -> list[dict]:
        jobs = [j for j in self._jobs if status is None or j["status"] == status]
        return sorted(jobs, key=lambda j: j["updated_on"], reverse=True)

    def summary(self) -> dict[str, int]:
        counts = Counter(j["status"] for j in self._jobs)
        return {status: counts[status] for status in STATUSES if counts[status]}

    def follow_ups_due(self) -> list[dict]:
        """Applications that have heard nothing for a week."""
        cutoff = (self.today() - timedelta(days=FOLLOW_UP_AFTER_DAYS)).isoformat()
        return [j for j in self._jobs if j["status"] in ("applied", "screening") and j["updated_on"] <= cutoff]

    def _save(self) -> None:
        write_text_atomic(self.path, json.dumps(self._jobs, indent=2))

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self._jobs = [j for j in data if isinstance(j, dict) and "company" in j]
        except (OSError, ValueError, TypeError):
            keep_damaged(self.path)
            self._jobs = []


# ---- resume versus job description ---------------------------------------------------------------

def career_review(text: str) -> str:
    profiles = {
        "Data analyst": ("sql", "excel", "tableau", "power bi", "statistics"),
        "Software developer": ("python", "java", "typescript", "git", "unit testing"),
        "Cloud operations engineer": ("linux", "aws", "azure", "kubernetes", "terraform"),
        "Project coordinator": ("project management", "scheduling", "budgeting", "stakeholders", "jira"),
        "Financial analyst": ("forecasting", "accounting", "excel", "financial modeling", "valuation"),
        "Product designer": ("figma", "prototyping", "user research", "wireframes", "usability"),
    }
    matches = [(role, [skill for skill in skills if re.search(r"\b" + skill + r"\b", text, re.I)])
               for role, skills in profiles.items()]
    ranked = sorted((m for m in matches if len(m[1]) >= 2), key=lambda m: -len(m[1]))
    lines = ["Possible role searches (word matches, not verified skills or live vacancies):"]
    lines += [f"- {role}: {', '.join(evidence)}\n  Search: https://www.linkedin.com/jobs/search/?keywords={quote_plus(role)}"
              for role, evidence in ranked[:3]] or [
        "Too few matching terms in my six role profiles to suggest a role reliably."]
    if not re.search(r"(?im)^\s*(?:projects|experience|work experience|employment)\b", text):
        lines.append("Make supporting work easier to find with an Experience or Projects heading.")
    if not re.search(r"\b\d+(?:\.\d+)?\s*(?:%|hours\b|users\b|customers\b|days\b)", text, re.I):
        lines.append("For one project, add the outcome or scale if you can substantiate it. Do not invent a metric.")
    lines.append("Next: copy a real job posting and say 'compare my resume against this job'.")
    return "\n".join(lines)

# Words every job advert uses. They say nothing about whether you fit.
_JOB_FILLER = {
    "used", "uses", "hiring", "hire", "hires", "daily", "weekly", "write", "writing", "written", "communication", "communicate",
    "experience", "team", "teams", "work", "working", "skills", "skill", "ability", "strong", "years", "year", "role",
    "job", "company", "responsibilities", "responsibility", "requirements", "requirement", "preferred", "required",
    "including", "etc", "knowledge", "understanding", "good", "excellent", "plus", "will", "looking", "candidate",
    "position", "opportunity", "join", "build", "building", "must", "should", "using", "use", "new", "well", "also",
    "across", "within", "support", "ensure", "help", "highly", "key", "high", "related", "relevant", "least",
    "degree", "bachelor", "master", "equivalent", "benefits", "salary", "apply", "application", "employer", "equal",
    "environment", "fast", "paced", "passion", "passionate", "motivated", "great", "like", "able", "need", "needs",
    "day", "time", "make", "get", "one", "two", "three", "way", "part", "us", "what", "who", "how", "about", "more",
    "other", "such", "than", "both", "over", "into", "their", "they", "them", "your", "you", "our", "we", "are", "the",
    "and", "for", "with", "that", "this", "have", "has", "from", "not", "all", "any", "can", "may", "per", "its", "his",
    "her", "was", "were", "been", "being", "but", "out", "off", "own", "she", "him", "who", "whom", "where", "when",
}
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9+#]*(?:\.[A-Za-z0-9]+)*")


def _stem(word: str) -> str:
    for suffix in ("ing", "es", "ed", "s"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def keywords(text: str, limit: int = 25) -> list[tuple[str, int]]:
    """The employer's most repeated meaningful words and phrases, with how often each appears."""
    words = [w.lower().rstrip(".") for w in _WORD.findall(text)]
    singles = Counter(w for w in words if w not in _JOB_FILLER and len(w) > 2)
    pairs = Counter(f"{a} {b}" for a, b in zip(words, words[1:])
                    if a != b and a not in _JOB_FILLER and b not in _JOB_FILLER and len(a) > 2 and len(b) > 2)
    phrases = {p: n for p, n in pairs.items() if n >= 2}
    covered = {w for p in phrases for w in p.split()}               # "machine learning" replaces its two words
    ranked = [(p, n) for p, n in phrases.items()] + [(w, n) for w, n in singles.items() if w not in covered]
    ranked.sort(key=lambda item: (-item[1], item[0]))
    return ranked[:limit]


@dataclass(frozen=True)
class MatchReport:
    score: int                       # 0 to 100: how much of the job's weighted vocabulary your resume uses
    matched: list[str]
    missing: list[str]


def match_report(resume: str, job: str, limit: int = 25) -> MatchReport:
    resume_text = resume.lower()
    resume_stems = {_stem(w.lower().rstrip(".")) for w in _WORD.findall(resume)}
    matched, missing, got, total = [], [], 0, 0
    for term, count in keywords(job, limit):
        weight = min(count, 5)
        total += weight
        present = term in resume_text if " " in term else _stem(term) in resume_stems
        if present:
            matched.append(term)
            got += weight
        else:
            missing.append(term)
    return MatchReport(round(100 * got / total) if total else 0, matched, missing)
