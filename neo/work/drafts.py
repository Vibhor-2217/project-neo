"""Drafts: emails and cover letters written for you to review. NEO has no way to send anything.

A draft is a file in data/drafts/ that you can read and edit. To send one, NEO can open your own mail program with the draft filled in
(a mailto link); pressing Send there is yours to do. Cover letters are written from YOUR résumé and the job text only; numbers in the
letter that appear in neither are listed as "check these", so NEO never quietly invents experience.
"""

import json
import re
import urllib.parse
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable


@dataclass
class Draft:
    kind: str                       # "email" or "cover letter" or "note"
    to: str
    subject: str
    body: str
    created: str
    checks: list[str] = field(default_factory=list)       # things the user must verify before using it
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:6])


class DraftStore:
    def __init__(self, folder: Path | None = None, now: Callable[[], datetime] = datetime.now):
        self.folder, self.now = (Path(folder) if folder else None), now
        self.drafts: dict[str, Draft] = {}
        if self.folder and self.folder.exists():
            for file in sorted(self.folder.glob("*.json")):
                try:
                    draft = Draft(**json.loads(file.read_text(encoding="utf-8")))
                    self.drafts[draft.id] = draft
                except (OSError, ValueError, TypeError):
                    continue

    def save(self, draft: Draft) -> Draft:
        self.drafts[draft.id] = draft
        if self.folder:
            self.folder.mkdir(parents=True, exist_ok=True)
            (self.folder / f"{draft.id}.json").write_text(json.dumps(asdict(draft), indent=1), encoding="utf-8")
            (self.folder / f"{draft.id}.txt").write_text(f"To: {draft.to}\nSubject: {draft.subject}\n\n{draft.body}\n", encoding="utf-8")
        return draft

    def latest(self) -> Draft | None:
        return max(self.drafts.values(), key=lambda d: d.created, default=None)

    def delete(self, draft_id: str) -> bool:
        if draft_id not in self.drafts:
            return False
        del self.drafts[draft_id]
        if self.folder:
            for ext in ("json", "txt"):
                (self.folder / f"{draft_id}.{ext}").unlink(missing_ok=True)
        return True


_NUMBER = re.compile(r"\b\d[\d,]*(?:\.\d+)?%?")


def unsupported_numbers(draft: str, *sources: str) -> list[str]:
    """Numbers in the draft that appear in none of the sources: possibly invented, so the user must check them."""
    known = {m.group(0).rstrip(".,") for source in sources for m in _NUMBER.finditer(source)}
    return sorted({m.group(0).rstrip(".,") for m in _NUMBER.finditer(draft) if m.group(0).rstrip(".,") not in known and len(m.group(0)) > 1})


EMAIL_SYSTEM = ("Write a short, clear email in a {tone} tone from the points given. Do not invent facts, dates, prices or promises that are not in the points. "
                "Reply with the email body only, no subject line, ending with the sender's first name.")
LETTER_SYSTEM = ("Write a one-page cover letter. Use ONLY facts from the RESUME and the JOB text. Do not invent employers, degrees, skills, or numbers. "
                 "Be specific about how the resume matches the job. Reply with the letter body only.")


def compose_email(store: DraftStore, complete: Callable[[str, str], str] | None, to: str, subject: str, points: str, sender: str = "",
                  tone: str = "polite") -> Draft:
    if complete is not None:
        try:
            body = complete(EMAIL_SYSTEM.format(tone=tone), f"Sender: {sender or 'me'}\nTo: {to or 'the recipient'}\nPoints:\n{points}").strip()
        except Exception:
            body = ""
    else:
        body = ""
    if not body:                                               # no model: a plain, honest draft from the points
        greeting = f"Hello {to.split('@')[0].split('.')[0].title()}," if to and "@" in to else "Hello,"
        body = f"{greeting}\n\n{points.strip()}\n\nBest regards,\n{sender or ''}".strip()
    checks = [f"Check the number {n}: it is not in what you told me." for n in unsupported_numbers(body, points)]
    return store.save(Draft("email", to, subject or "(no subject)", body, store.now().isoformat(), checks))


def blank_email(store: DraftStore, to: str, subject: str = "", sender: str = "") -> Draft:
    """An empty draft for "write an email to my boss": the greeting and sign-off only, for the user to fill in."""
    body = f"Hello,\n\n\n\nBest regards,\n{sender or ''}".strip()
    return store.save(Draft("email", to, subject or "(no subject)", body, store.now().isoformat(), []))


def compose_cover_letter(store: DraftStore, complete: Callable[[str, str], str] | None, resume: str, job: str, name: str = "", company: str = "") -> Draft:
    if complete is None:
        raise ValueError("a cover letter needs the language model, which is not running")
    body = complete(LETTER_SYSTEM, f"Name: {name or 'the applicant'}\nCompany: {company or 'the company'}\n<<<RESUME\n{resume[:3500]}\nRESUME>>>\n<<<JOB\n{job[:2500]}\nJOB>>>").strip()
    if not body:
        raise ValueError("the model gave no letter")
    checks = [f"Check the number {n}: it is in neither your resume nor the job text." for n in unsupported_numbers(body, resume, job)]
    return store.save(Draft("cover letter", "", f"Application{(' to ' + company) if company else ''}", body, store.now().isoformat(), checks))


def mailto_link(draft: Draft) -> str:
    """A link that opens the user's own mail program with the draft filled in. Sending is up to them."""
    query = urllib.parse.urlencode({"subject": draft.subject, "body": draft.body}, quote_via=urllib.parse.quote)
    return f"mailto:{urllib.parse.quote(draft.to, safe='@,')}?{query}"[:1900]
